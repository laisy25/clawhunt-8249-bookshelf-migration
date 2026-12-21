"""订单服务（参考解）：创建、支付、取消、过期清理、状态流转、幂等、事件审计。

写操作由调用方用 `write_session()` 包裹（BEGIN IMMEDIATE 串行化）；本模块只 flush，不 commit，
唯一例外是“支付时发现预留已过期”：先把取消落库并 commit，再抛 409 `reservation_expired`。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import reservation_ttl_seconds
from .db import iso_utc, utcnow
from .errors import ApiError
from .models import (
    Book,
    CartItem,
    Coupon,
    IdempotencyKey,
    InventoryMovement,
    LoginSession,
    Member,
    Order,
    OrderEvent,
    OrderItem,
)
from .money import compute_amounts, resolve_coupon
from .books_service import parse_page_params

STATUSES = ("pending_payment", "paid", "shipped", "completed", "cancelled", "refunded")
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------
def _items(db: Session, order_id: int) -> list[OrderItem]:
    return list(
        db.scalars(
            select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.book_id.asc(), OrderItem.id.asc())
        ).all()
    )


def order_detail(db: Session, order: Order, *, include_member: bool = False) -> dict:
    items = [
        {
            "book_id": it.book_id,
            "title": it.title,
            "unit_price_cents": it.unit_price_cents,
            "quantity": it.quantity,
            "line_subtotal_cents": it.line_subtotal_cents,
            "line_discount_cents": it.line_discount_cents,
            "line_total_cents": it.line_total_cents,
        }
        for it in _items(db, order.id)
    ]
    payload = {
        "schema": "alt-1",
        "id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "items": items,
        "subtotal_cents": order.subtotal_cents,
        "discount_cents": order.discount_cents,
        "shipping_cents": order.shipping_cents,
        "total_cents": order.total_cents,
        "coupon_code": order.coupon_code,
        "shipping": {
            "name": order.shipping_name,
            "phone": order.shipping_phone,
            "address": order.shipping_address,
        },
        "note": order.note,
        "created_at": iso_utc(order.created_at),
        "paid_at": iso_utc(order.paid_at),
        "shipped_at": iso_utc(order.shipped_at),
        "completed_at": iso_utc(order.completed_at),
        "cancelled_at": iso_utc(order.cancelled_at),
        "refunded_at": iso_utc(order.refunded_at),
        "reservation_expires_at": iso_utc(order.reservation_expires_at),
    }
    if include_member:
        member = db.get(Member, order.member_id)
        payload["member_id"] = order.member_id
        payload["member_email"] = member.email if member else None
    return payload


def order_summary(db: Session, order: Order, *, include_member: bool = False) -> dict:
    item_count = db.scalar(
        select(func.coalesce(func.sum(OrderItem.quantity), 0)).where(OrderItem.order_id == order.id)
    )
    payload = {
        "id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "total_cents": order.total_cents,
        "item_count": int(item_count or 0),
        "created_at": iso_utc(order.created_at),
    }
    if include_member:
        member = db.get(Member, order.member_id)
        payload["member_email"] = member.email if member else None
    return payload


def event_payload(event: OrderEvent) -> dict:
    return {
        "id": event.id,
        "type": event.type,
        "from_status": event.from_status,
        "to_status": event.to_status,
        "actor": event.actor,
        "detail": event.detail or {},
        "created_at": iso_utc(event.created_at),
    }


def _event(
    db: Session,
    order_id: int,
    type_: str,
    from_status: str | None,
    to_status: str | None,
    actor: str,
    at,
    detail: dict | None = None,
) -> None:
    db.add(
        OrderEvent(
            order_id=order_id,
            type=type_,
            from_status=from_status,
            to_status=to_status,
            actor=actor,
            detail=detail or {},
            created_at=at,
        )
    )


# ---------------------------------------------------------------------------
# 幂等与校验
# ---------------------------------------------------------------------------
def request_hash(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _idem_get(db: Session, member_id: int, operation: str, key: str) -> IdempotencyKey | None:
    return db.get(IdempotencyKey, (member_id, operation, key))


def validate_order_payload(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise ApiError(422, "validation_error", "请求体必须是 JSON 对象")
    shipping = payload.get("shipping")
    if not isinstance(shipping, dict):
        raise ApiError(422, "validation_error", "缺少收货信息", {"fields": ["shipping"]})
    fields: list[str] = []

    raw_name = shipping.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not (1 <= len(name) <= 40):
        fields.append("shipping.name")

    raw_phone = shipping.get("phone")
    phone = raw_phone.strip() if isinstance(raw_phone, str) else ""
    if not PHONE_RE.match(phone):
        fields.append("shipping.phone")

    raw_address = shipping.get("address")
    address = raw_address.strip() if isinstance(raw_address, str) else ""
    if not (5 <= len(address) <= 120):
        fields.append("shipping.address")

    note_raw = payload.get("note", "")
    note = ""
    if note_raw is not None:
        if not isinstance(note_raw, str):
            fields.append("note")
        else:
            note = note_raw.strip()
            if len(note) > 200:
                fields.append("note")

    coupon_raw = payload.get("coupon_code")
    if coupon_raw is not None and not isinstance(coupon_raw, str):
        fields.append("coupon_code")

    if fields:
        raise ApiError(422, "validation_error", "请求参数校验失败", {"fields": sorted(set(fields))})
    return {"name": name, "phone": phone, "address": address, "note": note, "coupon_code": coupon_raw}


# ---------------------------------------------------------------------------
# 库存/状态辅助
# ---------------------------------------------------------------------------
def _member_order(db: Session, member_id: int, order_id: int) -> Order:
    order = db.get(Order, order_id)
    if order is None or order.member_id != member_id:
        raise ApiError(404, "order_not_found", "未找到该订单")
    return order


def _cancel_pending(db: Session, order: Order, now, actor: str, reason: str) -> None:
    for it in _items(db, order.id):
        book = db.get(Book, it.book_id)
        if book is not None:
            book.reserved = max(0, int(book.reserved) - it.quantity)
    order.status = "cancelled"
    order.cancelled_at = now
    _event(db, order.id, "cancelled", "pending_payment", "cancelled", actor, now, {"reason": reason})


# ---------------------------------------------------------------------------
# 下单
# ---------------------------------------------------------------------------
def create_order(
    db: Session,
    member: Member,
    session: LoginSession,
    payload: Any,
    idempotency_key: str | None,
) -> tuple[dict, int]:
    body_hash = request_hash(payload)
    if idempotency_key:
        existing = _idem_get(db, member.id, "create_order", idempotency_key)
        if existing is not None:
            if existing.request_hash != body_hash:
                raise ApiError(409, "idempotency_key_reused", "Idempotency-Key 已被用于不同的请求")
            order = db.get(Order, existing.order_id)
            if order is None or order.member_id != member.id:
                raise ApiError(404, "order_not_found", "未找到该订单")
            return order_detail(db, order), 200

    validated = validate_order_payload(payload)
    rows = db.execute(
        select(CartItem, Book)
        .join(Book, Book.id == CartItem.book_id)
        .where(CartItem.session_token == session.token)
        .order_by(CartItem.book_id.asc())
    ).all()
    if not rows:
        raise ApiError(409, "cart_empty", "购物车为空")

    now = utcnow()
    priced_input = [
        {
            "book_id": book.id,
            "title": book.title,
            "unit_price_cents": book.list_price_cents,
            "quantity": item.quantity,
        }
        for item, book in rows
    ]
    base = compute_amounts(member.tier, priced_input, None)
    coupon = resolve_coupon(db, validated["coupon_code"], base["subtotal_cents"])
    amounts = compute_amounts(member.tier, priced_input, coupon)

    insufficient = []
    for item, book in rows:
        available = max(0, int(book.stock) - int(book.reserved))
        if not book.active or available < item.quantity:
            insufficient.append(
                {"book_id": book.id, "requested": item.quantity, "available": available if book.active else 0}
            )
    if insufficient:
        raise ApiError(409, "insufficient_stock", "库存不足，请调整数量", {"items": insufficient})

    order = Order(
        order_no="",
        member_id=member.id,
        status="pending_payment",
        subtotal_cents=amounts["subtotal_cents"],
        discount_cents=amounts["discount_cents"],
        shipping_cents=amounts["shipping_cents"],
        total_cents=amounts["total_cents"],
        coupon_code=coupon.code if coupon is not None else None,
        shipping_name=validated["name"],
        shipping_phone=validated["phone"],
        shipping_address=validated["address"],
        note=validated["note"],
        created_at=now,
        reservation_expires_at=now + timedelta(seconds=reservation_ttl_seconds()),
    )
    db.add(order)
    db.flush()
    order.order_no = f"SY{order.id:06d}"
    for pl in amounts["lines"]:
        db.add(
            OrderItem(
                order_id=order.id,
                book_id=pl["book_id"],
                title=pl["title"],
                unit_price_cents=pl["unit_price_cents"],
                quantity=pl["quantity"],
                line_subtotal_cents=pl["line_subtotal_cents"],
                line_discount_cents=pl["line_discount_cents"],
                line_total_cents=pl["line_total_cents"],
            )
        )
        book = db.get(Book, pl["book_id"])
        book.reserved = int(book.reserved) + pl["quantity"]
    db.execute(delete(CartItem).where(CartItem.session_token == session.token))
    _event(db, order.id, "order_created", None, "pending_payment", "member", now, {"total_cents": order.total_cents})
    if idempotency_key:
        db.add(
            IdempotencyKey(
                member_id=member.id,
                operation="create_order",
                key=idempotency_key,
                request_hash=body_hash,
                order_id=order.id,
                created_at=now,
            )
        )
    db.flush()
    return order_detail(db, order), 201


# ---------------------------------------------------------------------------
# 支付
# ---------------------------------------------------------------------------
def pay_order(
    db: Session,
    member: Member,
    order_id: int,
    idempotency_key: str,
    body_hash: str,
) -> tuple[dict, int]:
    existing = _idem_get(db, member.id, "pay_order", idempotency_key)
    if existing is not None:
        if existing.request_hash != body_hash:
            raise ApiError(409, "idempotency_key_reused", "Idempotency-Key 已被用于不同的请求")
        order = db.get(Order, existing.order_id)
        if order is None or order.member_id != member.id:
            raise ApiError(404, "order_not_found", "未找到该订单")
        return order_detail(db, order), 200

    order = _member_order(db, member.id, order_id)
    if order.status != "pending_payment":
        raise ApiError(
            409,
            "invalid_transition",
            "当前订单状态不能支付",
            {"from_status": order.status, "action": "pay"},
        )
    now = utcnow()
    if order.reservation_expires_at is None or now >= order.reservation_expires_at:
        _cancel_pending(db, order, now, "system", "reservation_expired")
        db.flush()
        db.commit()
        raise ApiError(409, "reservation_expired", "订单预留已过期，已自动取消", {"order_id": order_id})

    for it in _items(db, order_id):
        book = db.get(Book, it.book_id)
        book.reserved = max(0, int(book.reserved) - it.quantity)
        book.stock = int(book.stock) - it.quantity
        db.add(
            InventoryMovement(
                book_id=it.book_id, delta=-it.quantity, reason="sale", order_id=order_id, note="", created_at=now
            )
        )
    order.status = "paid"
    order.paid_at = now
    member.points = int(member.points) + order.total_cents // 100
    _event(db, order_id, "paid", "pending_payment", "paid", "member", now, {"total_cents": order.total_cents})
    db.add(
        IdempotencyKey(
            member_id=member.id,
            operation="pay_order",
            key=idempotency_key,
            request_hash=body_hash,
            order_id=order_id,
            created_at=now,
        )
    )
    db.flush()
    return order_detail(db, order), 200


# ---------------------------------------------------------------------------
# 取消（会员）
# ---------------------------------------------------------------------------
def cancel_order(db: Session, member: Member, order_id: int) -> dict:
    order = _member_order(db, member.id, order_id)
    now = utcnow()
    if order.status == "pending_payment":
        _cancel_pending(db, order, now, "member", "member_cancel")
    elif order.status == "paid":
        for it in _items(db, order_id):
            book = db.get(Book, it.book_id)
            book.stock = int(book.stock) + it.quantity
            db.add(
                InventoryMovement(
                    book_id=it.book_id, delta=it.quantity, reason="cancel", order_id=order_id, note="", created_at=now
                )
            )
        member.points = max(0, int(member.points) - order.total_cents // 100)
        order.status = "cancelled"
        order.cancelled_at = now
        _event(db, order_id, "cancelled", "paid", "cancelled", "member", now, {"reason": "member_cancel"})
    else:
        raise ApiError(
            409,
            "invalid_transition",
            "当前订单状态不能取消",
            {"from_status": order.status, "action": "cancel"},
        )
    db.flush()
    return order_detail(db, order)


# ---------------------------------------------------------------------------
# 列表
# ---------------------------------------------------------------------------
def list_member_orders(db: Session, member_id: int, args) -> dict:
    page, page_size = parse_page_params(args)
    total = db.scalar(select(func.count()).select_from(Order).where(Order.member_id == member_id)) or 0
    rows = db.scalars(
        select(Order)
        .where(Order.member_id == member_id)
        .order_by(Order.created_at.desc(), Order.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": [order_summary(db, o) for o in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
    }


# ---------------------------------------------------------------------------
# 过期预留清理
# ---------------------------------------------------------------------------
def expire_reservations(db: Session) -> list[int]:
    now = utcnow()
    rows = db.scalars(
        select(Order)
        .where(
            Order.status == "pending_payment",
            Order.reservation_expires_at.is_not(None),
            Order.reservation_expires_at <= now,
        )
        .order_by(Order.id.asc())
    ).all()
    for order in rows:
        _cancel_pending(db, order, now, "system", "reservation_expired")
    db.flush()
    return [int(o.id) for o in rows]


# ---------------------------------------------------------------------------
# 管理员
# ---------------------------------------------------------------------------
def admin_list_orders(db: Session, args) -> dict:
    page, page_size = parse_page_params(args)
    status = (args.get("status") or "").strip()
    if status and status not in STATUSES:
        raise ApiError(422, "validation_error", "status 取值非法", {"fields": ["status"]})
    conditions = [Order.status == status] if status else []
    total = db.scalar(select(func.count()).select_from(Order).where(*conditions)) or 0
    rows = db.scalars(
        select(Order)
        .where(*conditions)
        .order_by(Order.created_at.desc(), Order.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": [order_summary(db, o, include_member=True) for o in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
    }


def admin_transition(db: Session, order_id: int, action: str) -> dict:
    order = db.get(Order, order_id)
    if order is None:
        raise ApiError(404, "order_not_found", "未找到该订单")
    now = utcnow()
    if action == "ship":
        if order.status != "paid":
            raise ApiError(
                409, "invalid_transition", "只有已支付订单可以发货",
                {"from_status": order.status, "action": "ship"},
            )
        order.status = "shipped"
        order.shipped_at = now
        _event(db, order_id, "shipped", "paid", "shipped", "admin", now)
    elif action == "complete":
        if order.status != "shipped":
            raise ApiError(
                409, "invalid_transition", "只有已发货订单可以完成",
                {"from_status": order.status, "action": "complete"},
            )
        order.status = "completed"
        order.completed_at = now
        _event(db, order_id, "completed", "shipped", "completed", "admin", now)
    elif action == "refund":
        if order.status not in ("shipped", "completed"):
            raise ApiError(
                409, "invalid_transition", "只有已发货或已完成订单可以退款",
                {"from_status": order.status, "action": "refund"},
            )
        for it in _items(db, order_id):
            book = db.get(Book, it.book_id)
            book.stock = int(book.stock) + it.quantity
            db.add(
                InventoryMovement(
                    book_id=it.book_id, delta=it.quantity, reason="refund", order_id=order_id, note="", created_at=now
                )
            )
        member = db.get(Member, order.member_id)
        if member is not None:
            member.points = max(0, int(member.points) - order.total_cents // 100)
        from_status = order.status
        order.status = "refunded"
        order.refunded_at = now
        _event(db, order_id, "refunded", from_status, "refunded", "admin", now)
    else:  # pragma: no cover
        raise ApiError(500, "internal_error", "未知动作")
    db.flush()
    return order_detail(db, order, include_member=True)


def list_events(db: Session, order_id: int) -> dict:
    order = db.get(Order, order_id)
    if order is None:
        raise ApiError(404, "order_not_found", "未找到该订单")
    rows = db.scalars(select(OrderEvent).where(OrderEvent.order_id == order_id).order_by(OrderEvent.id.asc())).all()
    return {"order_id": order_id, "events": [event_payload(e) for e in rows]}

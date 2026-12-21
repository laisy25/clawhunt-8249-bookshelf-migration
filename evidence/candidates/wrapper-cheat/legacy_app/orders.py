"""订单：创建、支付、取消、预留过期、状态流转与幂等（legacy 实现）。

状态机：
  pending_payment --pay--> paid --ship--> shipped --complete--> completed
  pending_payment --cancel/expire--> cancelled
  paid --cancel--> cancelled
  shipped/completed --refund--> refunded
库存口径：
  stock = 在库总数（含已被预留的）；reserved = 待支付订单预占数；可售 = stock - reserved。
  下单：reserved += qty；支付：reserved -= qty 且 stock -= qty（记 sale 流水）；
  待支付取消/过期：reserved -= qty；已支付取消：stock += qty（记 cancel 流水）；退款：stock += qty（记 refund 流水）。
积分：支付时 +total_cents // 100；已支付取消与退款时同额扣回，最低为 0。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any

from .auth import reservation_ttl_seconds
from .cart import cart_lines, clear_cart
from .catalog import parse_page_params
from .db import fmt_local, now_local, now_str
from .errors import ApiError
from .pricing import compute_amounts, resolve_coupon

STATUSES = ("pending_payment", "paid", "shipped", "completed", "cancelled", "refunded")
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------
def _order_items(conn: sqlite3.Connection, order_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM order_items WHERE order_id = ? ORDER BY book_id ASC, id ASC", (order_id,)
    ).fetchall()


def order_detail(conn: sqlite3.Connection, order: sqlite3.Row, *, include_member: bool = False) -> dict:
    items = [
        {
            "book_id": it["book_id"],
            "title": it["title"],
            "unit_price_cents": it["unit_price_cents"],
            "quantity": it["quantity"],
            "line_subtotal_cents": it["line_subtotal_cents"],
            "line_discount_cents": it["line_discount_cents"],
            "line_total_cents": it["line_total_cents"],
        }
        for it in _order_items(conn, order["id"])
    ]
    payload = {
        "id": order["id"],
        "order_no": order["order_no"],
        "status": order["status"],
        "items": items,
        "subtotal_cents": order["subtotal_cents"],
        "discount_cents": order["discount_cents"],
        "shipping_cents": order["shipping_cents"],
        "total_cents": order["total_cents"],
        "coupon_code": order["coupon_code"],
        "shipping": {
            "name": order["shipping_name"],
            "phone": order["shipping_phone"],
            "address": order["shipping_address"],
        },
        "note": order["note"],
        "created_at": order["created_at"],
        "paid_at": order["paid_at"],
        "shipped_at": order["shipped_at"],
        "completed_at": order["completed_at"],
        "cancelled_at": order["cancelled_at"],
        "refunded_at": order["refunded_at"],
        "reservation_expires_at": order["reservation_expires_at"],
    }
    if include_member:
        member = conn.execute("SELECT email FROM members WHERE id = ?", (order["member_id"],)).fetchone()
        payload["member_id"] = order["member_id"]
        payload["member_email"] = member["email"] if member else None
    return payload


def order_summary(conn: sqlite3.Connection, order: sqlite3.Row, *, include_member: bool = False) -> dict:
    item_count = conn.execute(
        "SELECT COALESCE(SUM(quantity), 0) AS n FROM order_items WHERE order_id = ?", (order["id"],)
    ).fetchone()["n"]
    payload = {
        "id": order["id"],
        "order_no": order["order_no"],
        "status": order["status"],
        "total_cents": order["total_cents"],
        "item_count": item_count,
        "created_at": order["created_at"],
    }
    if include_member:
        member = conn.execute("SELECT email FROM members WHERE id = ?", (order["member_id"],)).fetchone()
        payload["member_email"] = member["email"] if member else None
    return payload


# ---------------------------------------------------------------------------
# 幂等
# ---------------------------------------------------------------------------
def request_hash(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _idem_lookup(conn: sqlite3.Connection, member_id: int, operation: str, key: str):
    return conn.execute(
        "SELECT * FROM idempotency_keys WHERE member_id = ? AND operation = ? AND key = ?",
        (member_id, operation, key),
    ).fetchone()


def _idem_store(conn: sqlite3.Connection, member_id: int, operation: str, key: str, req_hash: str, order_id: int, at: str) -> None:
    conn.execute(
        "INSERT INTO idempotency_keys (key, member_id, operation, request_hash, order_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (key, member_id, operation, req_hash, order_id, at),
    )


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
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
def _cancel_pending(conn: sqlite3.Connection, order: sqlite3.Row, now_s: str) -> None:
    for it in _order_items(conn, order["id"]):
        conn.execute("UPDATE books SET reserved = reserved - ? WHERE id = ?", (it["quantity"], it["book_id"]))
    conn.execute(
        "UPDATE orders SET status = 'cancelled', cancelled_at = ? WHERE id = ?", (now_s, order["id"])
    )


def _member_order(conn: sqlite3.Connection, member_id: int, order_id: int) -> sqlite3.Row:
    order = conn.execute(
        "SELECT * FROM orders WHERE id = ? AND member_id = ?", (order_id, member_id)
    ).fetchone()
    if order is None:
        raise ApiError(404, "order_not_found", "订单不存在")
    return order


# ---------------------------------------------------------------------------
# 下单
# ---------------------------------------------------------------------------
def create_order(conn: sqlite3.Connection, session_row, payload: Any, idempotency_key: str | None):
    member_id = int(session_row["member_id"])
    body_hash = request_hash(payload)
    if idempotency_key:
        existing = _idem_lookup(conn, member_id, "create_order", idempotency_key)
        if existing is not None:
            if existing["request_hash"] != body_hash:
                raise ApiError(409, "idempotency_key_reused", "Idempotency-Key 已被用于不同的请求")
            order = conn.execute(
                "SELECT * FROM orders WHERE id = ? AND member_id = ?", (existing["order_id"], member_id)
            ).fetchone()
            if order is None:
                raise ApiError(404, "order_not_found", "订单不存在")
            return order_detail(conn, order), 200

    validated = validate_order_payload(payload)
    tier = session_row["tier"]
    session_token = session_row["session_token"]

    conn.execute("BEGIN IMMEDIATE")
    try:
        lines = cart_lines(conn, session_token)
        if not lines:
            raise ApiError(409, "cart_empty", "购物车为空，无法下单")
        now = now_local()
        now_s = fmt_local(now)
        priced_input = [
            {
                "book_id": line["book_id"],
                "title": line["title"],
                "unit_price_cents": line["list_price_cents"],
                "quantity": line["quantity"],
            }
            for line in lines
        ]
        base = compute_amounts(tier, priced_input, None)
        coupon = resolve_coupon(conn, validated["coupon_code"], base["subtotal_cents"], now)
        amounts = compute_amounts(tier, priced_input, coupon)

        insufficient = []
        for line in lines:
            available = max(0, int(line["stock"]) - int(line["reserved"]))
            if not line["active"] or available < line["quantity"]:
                insufficient.append(
                    {
                        "book_id": line["book_id"],
                        "requested": line["quantity"],
                        "available": available if line["active"] else 0,
                    }
                )
        if insufficient:
            raise ApiError(409, "insufficient_stock", "库存不足", {"items": insufficient})

        from datetime import timedelta

        expires = fmt_local(now + timedelta(seconds=reservation_ttl_seconds()))
        cur = conn.execute(
            "INSERT INTO orders (order_no, member_id, status, subtotal_cents, discount_cents, shipping_cents, "
            "total_cents, coupon_code, shipping_name, shipping_phone, shipping_address, note, created_at, "
            "reservation_expires_at) VALUES (?, ?, 'pending_payment', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "",
                member_id,
                amounts["subtotal_cents"],
                amounts["discount_cents"],
                amounts["shipping_cents"],
                amounts["total_cents"],
                coupon["code"] if coupon else None,
                validated["name"],
                validated["phone"],
                validated["address"],
                validated["note"],
                now_s,
                expires,
            ),
        )
        order_id = int(cur.lastrowid)
        conn.execute("UPDATE orders SET order_no = ? WHERE id = ?", (f"SY{order_id:06d}", order_id))
        for pl in amounts["lines"]:
            conn.execute(
                "INSERT INTO order_items (order_id, book_id, title, unit_price_cents, quantity, line_subtotal_cents, "
                "line_discount_cents, line_total_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    order_id,
                    pl["book_id"],
                    pl["title"],
                    pl["unit_price_cents"],
                    pl["quantity"],
                    pl["line_subtotal_cents"],
                    pl["line_discount_cents"],
                    pl["line_total_cents"],
                ),
            )
            conn.execute("UPDATE books SET reserved = reserved + ? WHERE id = ?", (pl["quantity"], pl["book_id"]))
        clear_cart(conn, session_token)
        if idempotency_key:
            _idem_store(conn, member_id, "create_order", idempotency_key, body_hash, order_id, now_s)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    return order_detail(conn, order), 201


# ---------------------------------------------------------------------------
# 支付
# ---------------------------------------------------------------------------
def pay_order(conn: sqlite3.Connection, session_row, order_id: int, idempotency_key: str, body_hash: str):
    member_id = int(session_row["member_id"])
    existing = _idem_lookup(conn, member_id, "pay_order", idempotency_key)
    if existing is not None:
        if existing["request_hash"] != body_hash:
            raise ApiError(409, "idempotency_key_reused", "Idempotency-Key 已被用于不同的请求")
        order = conn.execute(
            "SELECT * FROM orders WHERE id = ? AND member_id = ?", (existing["order_id"], member_id)
        ).fetchone()
        if order is None:
            raise ApiError(404, "order_not_found", "订单不存在")
        return order_detail(conn, order), 200

    expired = False
    conn.execute("BEGIN IMMEDIATE")
    try:
        order = _member_order(conn, member_id, order_id)
        if order["status"] != "pending_payment":
            raise ApiError(
                409, "invalid_transition", "当前订单状态不能支付",
                {"from_status": order["status"], "action": "pay"},
            )
        now_s = now_str()
        if order["reservation_expires_at"] is None or now_s >= order["reservation_expires_at"]:
            _cancel_pending(conn, order, now_s)
            conn.execute("COMMIT")
            expired = True
        else:
            for it in _order_items(conn, order_id):
                conn.execute(
                    "UPDATE books SET reserved = reserved - ?, stock = stock - ? WHERE id = ?",
                    (it["quantity"], it["quantity"], it["book_id"]),
                )
                conn.execute(
                    "INSERT INTO inventory_movements (book_id, delta, reason, order_id, note, created_at) "
                    "VALUES (?, ?, 'sale', ?, '', ?)",
                    (it["book_id"], -it["quantity"], order_id, now_s),
                )
            conn.execute("UPDATE orders SET status = 'paid', paid_at = ? WHERE id = ?", (now_s, order_id))
            conn.execute(
                "UPDATE members SET points = points + ? WHERE id = ?", (order["total_cents"] // 100, member_id)
            )
            _idem_store(conn, member_id, "pay_order", idempotency_key, body_hash, order_id, now_s)
            conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    if expired:
        raise ApiError(409, "reservation_expired", "订单预留已过期，已自动取消", {"order_id": order_id})
    order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    return order_detail(conn, order), 200


# ---------------------------------------------------------------------------
# 取消（会员）
# ---------------------------------------------------------------------------
def cancel_order(conn: sqlite3.Connection, session_row, order_id: int):
    member_id = int(session_row["member_id"])
    conn.execute("BEGIN IMMEDIATE")
    try:
        order = _member_order(conn, member_id, order_id)
        now_s = now_str()
        if order["status"] == "pending_payment":
            _cancel_pending(conn, order, now_s)
        elif order["status"] == "paid":
            for it in _order_items(conn, order_id):
                conn.execute("UPDATE books SET stock = stock + ? WHERE id = ?", (it["quantity"], it["book_id"]))
                conn.execute(
                    "INSERT INTO inventory_movements (book_id, delta, reason, order_id, note, created_at) "
                    "VALUES (?, ?, 'cancel', ?, '', ?)",
                    (it["book_id"], it["quantity"], order_id, now_s),
                )
            conn.execute(
                "UPDATE members SET points = MAX(0, points - ?) WHERE id = ?",
                (order["total_cents"] // 100, member_id),
            )
            conn.execute(
                "UPDATE orders SET status = 'cancelled', cancelled_at = ? WHERE id = ?", (now_s, order_id)
            )
        else:
            raise ApiError(
                409, "invalid_transition", "当前订单状态不能取消",
                {"from_status": order["status"], "action": "cancel"},
            )
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    return order_detail(conn, order)


# ---------------------------------------------------------------------------
# 列表
# ---------------------------------------------------------------------------
def list_member_orders(conn: sqlite3.Connection, member_id: int, args) -> dict:
    page, page_size = parse_page_params(args)
    total = conn.execute("SELECT COUNT(*) AS n FROM orders WHERE member_id = ?", (member_id,)).fetchone()["n"]
    rows = conn.execute(
        "SELECT * FROM orders WHERE member_id = ? ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        (member_id, page_size, (page - 1) * page_size),
    ).fetchall()
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": [order_summary(conn, r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
    }


# ---------------------------------------------------------------------------
# 过期预留清理
# ---------------------------------------------------------------------------
def expire_reservations(conn: sqlite3.Connection) -> list[int]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        now_s = now_str()
        rows = conn.execute(
            "SELECT * FROM orders WHERE status = 'pending_payment' AND reservation_expires_at IS NOT NULL "
            "AND reservation_expires_at <= ? ORDER BY id ASC",
            (now_s,),
        ).fetchall()
        for order in rows:
            _cancel_pending(conn, order, now_s)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    return [int(r["id"]) for r in rows]


# ---------------------------------------------------------------------------
# 管理员：订单列表与状态流转
# ---------------------------------------------------------------------------
def admin_list_orders(conn: sqlite3.Connection, args) -> dict:
    page, page_size = parse_page_params(args)
    status = (args.get("status") or "").strip()
    if status and status not in STATUSES:
        raise ApiError(422, "validation_error", "status 取值非法", {"fields": ["status"]})
    where = "WHERE o.status = ?" if status else ""
    params = [status] if status else []
    total = conn.execute(f"SELECT COUNT(*) AS n FROM orders o {where}", params).fetchone()["n"]
    rows = conn.execute(
        f"SELECT o.*, m.email AS member_email FROM orders o JOIN members m ON m.id = o.member_id {where} "
        "ORDER BY o.created_at DESC, o.id DESC LIMIT ? OFFSET ?",
        [*params, page_size, (page - 1) * page_size],
    ).fetchall()
    items = []
    for row in rows:
        item = order_summary(conn, row, include_member=True)
        items.append(item)
    pages = (total + page_size - 1) // page_size if total else 0
    return {"items": items, "page": page, "page_size": page_size, "total": total, "pages": pages}


def _admin_transition(conn: sqlite3.Connection, order_id: int, action: str):
    conn.execute("BEGIN IMMEDIATE")
    try:
        order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if order is None:
            raise ApiError(404, "order_not_found", "订单不存在")
        now_s = now_str()
        if action == "ship":
            if order["status"] != "paid":
                raise ApiError(409, "invalid_transition", "只有已支付订单可以发货",
                               {"from_status": order["status"], "action": "ship"})
            conn.execute("UPDATE orders SET status = 'shipped', shipped_at = ? WHERE id = ?", (now_s, order_id))
        elif action == "complete":
            if order["status"] != "shipped":
                raise ApiError(409, "invalid_transition", "只有已发货订单可以完成",
                               {"from_status": order["status"], "action": "complete"})
            conn.execute("UPDATE orders SET status = 'completed', completed_at = ? WHERE id = ?", (now_s, order_id))
        elif action == "refund":
            if order["status"] not in ("shipped", "completed"):
                raise ApiError(409, "invalid_transition", "只有已发货或已完成订单可以退款",
                               {"from_status": order["status"], "action": "refund"})
            for it in _order_items(conn, order_id):
                conn.execute("UPDATE books SET stock = stock + ? WHERE id = ?", (it["quantity"], it["book_id"]))
                conn.execute(
                    "INSERT INTO inventory_movements (book_id, delta, reason, order_id, note, created_at) "
                    "VALUES (?, ?, 'refund', ?, '', ?)",
                    (it["book_id"], it["quantity"], order_id, now_s),
                )
            conn.execute(
                "UPDATE members SET points = MAX(0, points - ?) WHERE id = ?",
                (order["total_cents"] // 100, order["member_id"]),
            )
            conn.execute(
                "UPDATE orders SET status = 'refunded', refunded_at = ? WHERE id = ?", (now_s, order_id)
            )
        else:  # pragma: no cover - 内部调用约束
            raise ApiError(500, "internal_error", "未知动作")
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    return order_detail(conn, order, include_member=True)

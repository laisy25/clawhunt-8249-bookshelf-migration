"""管理员服务（参考解）：图书库存、库存流水、销售报表（按 Asia/Shanghai 自然日）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import iso_utc, local_day, utcnow
from .errors import ApiError
from .models import Book, InventoryMovement, Order

MAX_ADJUST = 10000


def admin_book_dict(book: Book) -> dict:
    available = max(0, int(book.stock) - int(book.reserved))
    return {
        "id": book.id,
        "isbn": book.isbn,
        "title": book.title,
        "author": book.author,
        "category": book.category,
        "description": book.description,
        "list_price_cents": book.list_price_cents,
        "stock": book.stock,
        "reserved": book.reserved,
        "stock_available": available,
        "active": bool(book.active),
        "listed_at": iso_utc(book.listed_at),
    }


def admin_list_books(db: Session) -> dict:
    rows = db.scalars(select(Book).order_by(Book.id.asc())).all()
    return {"items": [admin_book_dict(b) for b in rows]}


def adjust_stock(db: Session, book_id: int, payload) -> dict:
    if not isinstance(payload, dict):
        raise ApiError(422, "validation_error", "请求体必须是 JSON 对象")
    delta = payload.get("delta")
    if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0 or abs(delta) > MAX_ADJUST:
        raise ApiError(422, "validation_error", "delta 必须是非零整数且绝对值不超过 10000", {"fields": ["delta"]})
    note_raw = payload.get("note", "")
    note = ""
    if note_raw is not None:
        if not isinstance(note_raw, str):
            raise ApiError(422, "validation_error", "note 必须是字符串", {"fields": ["note"]})
        note = note_raw.strip()
        if len(note) > 200:
            raise ApiError(422, "validation_error", "note 最长 200 字", {"fields": ["note"]})

    book = db.get(Book, book_id)
    if book is None:
        raise ApiError(404, "book_not_found", "图书不存在")
    new_stock = int(book.stock) + delta
    if new_stock < int(book.reserved):
        raise ApiError(
            409,
            "stock_below_reserved",
            "调整后库存不能低于已预留数量",
            {"stock": book.stock, "reserved": book.reserved, "delta": delta},
        )
    now = utcnow()
    book.stock = new_stock
    db.add(InventoryMovement(book_id=book_id, delta=delta, reason="adjust", order_id=None, note=note, created_at=now))
    db.flush()
    return admin_book_dict(book)


def list_movements(db: Session, book_id: int) -> dict:
    book = db.get(Book, book_id)
    if book is None:
        raise ApiError(404, "book_not_found", "图书不存在")
    rows = db.scalars(
        select(InventoryMovement).where(InventoryMovement.book_id == book_id).order_by(InventoryMovement.id.asc())
    ).all()
    items = [
        {
            "id": m.id,
            "book_id": m.book_id,
            "delta": m.delta,
            "reason": m.reason,
            "order_id": m.order_id,
            "note": m.note,
            "created_at": iso_utc(m.created_at),
        }
        for m in rows
    ]
    return {"book_id": book_id, "items": items}


def _parse_date(raw: str, field: str) -> date:
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ApiError(422, "validation_error", f"{field} 必须是 YYYY-MM-DD", {"fields": [field]})


def sales_report(db: Session, args) -> dict:
    today = local_day(utcnow())
    today_date = date.fromisoformat(today)
    raw_to = (args.get("to") or "").strip()
    raw_from = (args.get("from") or "").strip()
    to = _parse_date(raw_to, "to") if raw_to else today_date
    start = _parse_date(raw_from, "from") if raw_from else to - timedelta(days=6)
    if start > to:
        raise ApiError(422, "validation_error", "from 不能晚于 to", {"fields": ["from", "to"]})
    if (to - start).days > 366:
        raise ApiError(422, "validation_error", "查询区间最长 367 天", {"fields": ["from", "to"]})

    buckets: dict[str, dict] = {}
    cursor = start
    while cursor <= to:
        buckets[cursor.isoformat()] = {"paid_orders": 0, "gross_cents": 0, "refunds_cents": 0}
        cursor += timedelta(days=1)

    orders = db.scalars(select(Order).where((Order.paid_at.is_not(None)) | (Order.refunded_at.is_not(None)))).all()
    for order in orders:
        if order.paid_at is not None:
            day = local_day(order.paid_at)
            if day in buckets:
                buckets[day]["paid_orders"] += 1
                buckets[day]["gross_cents"] += int(order.total_cents)
        if order.refunded_at is not None:
            day = local_day(order.refunded_at)
            if day in buckets:
                buckets[day]["refunds_cents"] += int(order.total_cents)

    out_rows = []
    totals = {"paid_orders": 0, "gross_cents": 0, "refunds_cents": 0, "net_cents": 0}
    for day in sorted(buckets):
        bucket = buckets[day]
        net = bucket["gross_cents"] - bucket["refunds_cents"]
        out_rows.append({"date": day, **bucket, "net_cents": net})
        totals["paid_orders"] += bucket["paid_orders"]
        totals["gross_cents"] += bucket["gross_cents"]
        totals["refunds_cents"] += bucket["refunds_cents"]
    totals["net_cents"] = totals["gross_cents"] - totals["refunds_cents"]
    return {"from": start.isoformat(), "to": to.isoformat(), "rows": out_rows, "totals": totals}

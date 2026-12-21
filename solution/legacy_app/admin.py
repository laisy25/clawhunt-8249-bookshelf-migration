"""管理员接口：图书库存、库存流水、销售报表（legacy 实现）。"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from .db import fmt_local, now_local
from .errors import ApiError

MAX_ADJUST = 10000


def admin_book_dict(row) -> dict:
    available = max(0, int(row["stock"]) - int(row["reserved"]))
    return {
        "id": row["id"],
        "isbn": row["isbn"],
        "title": row["title"],
        "author": row["author"],
        "category": row["category"],
        "description": row["description"],
        "list_price_cents": row["list_price_cents"],
        "stock": row["stock"],
        "reserved": row["reserved"],
        "stock_available": available,
        "active": bool(row["active"]),
        "listed_at": row["listed_at"],
    }


def admin_list_books(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT * FROM books ORDER BY id ASC").fetchall()
    return {"items": [admin_book_dict(r) for r in rows]}


def adjust_stock(conn: sqlite3.Connection, book_id: int, payload) -> dict:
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

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if row is None:
            raise ApiError(404, "book_not_found", "图书不存在")
        new_stock = int(row["stock"]) + delta
        if new_stock < int(row["reserved"]):
            raise ApiError(
                409, "stock_below_reserved", "调整后库存不能低于已预留数量",
                {"stock": row["stock"], "reserved": row["reserved"], "delta": delta},
            )
        now_s = fmt_local(now_local())
        conn.execute("UPDATE books SET stock = ? WHERE id = ?", (new_stock, book_id))
        conn.execute(
            "INSERT INTO inventory_movements (book_id, delta, reason, order_id, note, created_at) "
            "VALUES (?, ?, 'adjust', NULL, ?, ?)",
            (book_id, delta, note, now_s),
        )
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    return admin_book_dict(row)


def list_movements(conn: sqlite3.Connection, book_id: int) -> dict:
    book = conn.execute("SELECT id FROM books WHERE id = ?", (book_id,)).fetchone()
    if book is None:
        raise ApiError(404, "book_not_found", "图书不存在")
    rows = conn.execute(
        "SELECT * FROM inventory_movements WHERE book_id = ? ORDER BY id ASC", (book_id,)
    ).fetchall()
    items = [
        {
            "id": r["id"],
            "book_id": r["book_id"],
            "delta": r["delta"],
            "reason": r["reason"],
            "order_id": r["order_id"],
            "note": r["note"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    return {"book_id": book_id, "items": items}


def _parse_date(raw: str, field: str) -> date:
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ApiError(422, "validation_error", f"{field} 必须是 YYYY-MM-DD", {"fields": [field]})


def sales_report(conn: sqlite3.Connection, args) -> dict:
    """按 Asia/Shanghai 自然日统计：paid_at 落在当日的订单计入 gross 与 paid_orders；
    refunded_at 落在当日的订单计入 refunds；net = gross - refunds；区间内无活动的日期补零。"""
    today = now_local().date()
    raw_to = (args.get("to") or "").strip()
    raw_from = (args.get("from") or "").strip()
    to = _parse_date(raw_to, "to") if raw_to else today
    if raw_from:
        start = _parse_date(raw_from, "from")
    else:
        start = to - timedelta(days=6)
    if start > to:
        raise ApiError(422, "validation_error", "from 不能晚于 to", {"fields": ["from", "to"]})
    if (to - start).days > 366:
        raise ApiError(422, "validation_error", "查询区间最长 367 天", {"fields": ["from", "to"]})

    rows = conn.execute(
        "SELECT total_cents, paid_at, refunded_at FROM orders WHERE paid_at IS NOT NULL OR refunded_at IS NOT NULL"
    ).fetchall()
    buckets: dict[str, dict] = {}
    cursor = start
    while cursor <= to:
        buckets[cursor.isoformat()] = {"paid_orders": 0, "gross_cents": 0, "refunds_cents": 0}
        cursor += timedelta(days=1)

    for row in rows:
        if row["paid_at"]:
            day = row["paid_at"][:10]
            if day in buckets:
                buckets[day]["paid_orders"] += 1
                buckets[day]["gross_cents"] += int(row["total_cents"])
        if row["refunded_at"]:
            day = row["refunded_at"][:10]
            if day in buckets:
                buckets[day]["refunds_cents"] += int(row["total_cents"])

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

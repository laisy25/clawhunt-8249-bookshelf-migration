"""购物车（legacy 实现）：按会话存储，不预占库存。"""
from __future__ import annotations

import sqlite3

from .db import now_str
from .errors import ApiError

MAX_QTY = 99


def _parse_quantity(raw) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ApiError(422, "validation_error", "quantity 必须是 1..99 的整数", {"fields": ["quantity"]})
    if raw < 1 or raw > MAX_QTY:
        raise ApiError(422, "validation_error", f"quantity 必须是 1..{MAX_QTY} 的整数", {"fields": ["quantity"]})
    return raw


def cart_payload(conn: sqlite3.Connection, session_token: str) -> dict:
    rows = conn.execute(
        "SELECT c.book_id, c.quantity, b.title, b.author, b.list_price_cents, b.stock, b.reserved "
        "FROM cart_items c JOIN books b ON b.id = c.book_id "
        "WHERE c.session_token = ? ORDER BY c.book_id ASC",
        (session_token,),
    ).fetchall()
    items = []
    item_count = 0
    subtotal = 0
    for row in rows:
        line = row["list_price_cents"] * row["quantity"]
        items.append(
            {
                "book_id": row["book_id"],
                "title": row["title"],
                "author": row["author"],
                "unit_price_cents": row["list_price_cents"],
                "quantity": row["quantity"],
                "line_subtotal_cents": line,
                "stock_available": max(0, int(row["stock"]) - int(row["reserved"])),
            }
        )
        item_count += row["quantity"]
        subtotal += line
    return {"items": items, "item_count": item_count, "subtotal_cents": subtotal}


def cart_lines(conn: sqlite3.Connection, session_token: str) -> list[dict]:
    """结算用：返回购物车行与图书快照，按 book_id 升序。"""
    rows = conn.execute(
        "SELECT c.book_id, c.quantity, b.title, b.list_price_cents, b.stock, b.reserved, b.active "
        "FROM cart_items c JOIN books b ON b.id = c.book_id "
        "WHERE c.session_token = ? ORDER BY c.book_id ASC",
        (session_token,),
    ).fetchall()
    return [dict(r) for r in rows]


def add_item(conn: sqlite3.Connection, session_token: str, book_id, quantity) -> dict:
    if isinstance(book_id, bool) or not isinstance(book_id, int):
        raise ApiError(422, "validation_error", "book_id 必须是整数", {"fields": ["book_id"]})
    quantity = _parse_quantity(quantity)
    conn.execute("BEGIN IMMEDIATE")
    try:
        book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if book is None or not book["active"]:
            raise ApiError(404, "book_not_found", "图书不存在或已下架")
        current = conn.execute(
            "SELECT quantity FROM cart_items WHERE session_token = ? AND book_id = ?",
            (session_token, book_id),
        ).fetchone()
        new_qty = (current["quantity"] if current else 0) + quantity
        if new_qty > MAX_QTY:
            raise ApiError(422, "validation_error", f"单本图书最多购买 {MAX_QTY} 本", {"fields": ["quantity"]})
        available = max(0, int(book["stock"]) - int(book["reserved"]))
        if new_qty > available:
            raise ApiError(
                409,
                "insufficient_stock",
                "库存不足",
                {"items": [{"book_id": book_id, "requested": new_qty, "available": available}]},
            )
        if current:
            conn.execute(
                "UPDATE cart_items SET quantity = ? WHERE session_token = ? AND book_id = ?",
                (new_qty, session_token, book_id),
            )
        else:
            conn.execute(
                "INSERT INTO cart_items (session_token, book_id, quantity, added_at) VALUES (?, ?, ?, ?)",
                (session_token, book_id, new_qty, now_str()),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return cart_payload(conn, session_token)


def set_item(conn: sqlite3.Connection, session_token: str, book_id: int, quantity) -> dict:
    quantity = _parse_quantity(quantity)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT c.quantity, b.stock, b.reserved, b.active FROM cart_items c JOIN books b ON b.id = c.book_id "
            "WHERE c.session_token = ? AND c.book_id = ?",
            (session_token, book_id),
        ).fetchone()
        if row is None:
            raise ApiError(404, "cart_item_not_found", "购物车中没有这本图书")
        available = max(0, int(row["stock"]) - int(row["reserved"]))
        if quantity > available:
            raise ApiError(
                409,
                "insufficient_stock",
                "库存不足",
                {"items": [{"book_id": book_id, "requested": quantity, "available": available}]},
            )
        conn.execute(
            "UPDATE cart_items SET quantity = ? WHERE session_token = ? AND book_id = ?",
            (quantity, session_token, book_id),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return cart_payload(conn, session_token)


def remove_item(conn: sqlite3.Connection, session_token: str, book_id: int) -> dict:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM cart_items WHERE session_token = ? AND book_id = ?", (session_token, book_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return cart_payload(conn, session_token)


def clear_cart(conn: sqlite3.Connection, session_token: str) -> None:
    conn.execute("DELETE FROM cart_items WHERE session_token = ?", (session_token,))

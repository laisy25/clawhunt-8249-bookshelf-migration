"""购物车（参考解，行为与 legacy 等价）。"""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .db import utcnow
from .errors import ApiError
from .models import Book, CartItem

MAX_QTY = 99


def _parse_quantity(raw) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ApiError(422, "validation_error", "quantity 必须是 1..99 的整数", {"fields": ["quantity"]})
    if raw < 1 or raw > MAX_QTY:
        raise ApiError(422, "validation_error", f"quantity 必须是 1..{MAX_QTY} 的整数", {"fields": ["quantity"]})
    return raw


def cart_payload(db: Session, session_token: str) -> dict:
    rows = db.execute(
        select(CartItem, Book)
        .join(Book, Book.id == CartItem.book_id)
        .where(CartItem.session_token == session_token)
        .order_by(CartItem.book_id.asc())
    ).all()
    items = []
    item_count = 0
    subtotal = 0
    for item, book in rows:
        line = book.list_price_cents * item.quantity
        items.append(
            {
                "book_id": book.id,
                "title": book.title,
                "author": book.author,
                "unit_price_cents": book.list_price_cents,
                "quantity": item.quantity,
                "line_subtotal_cents": line,
                "stock_available": max(0, int(book.stock) - int(book.reserved)),
            }
        )
        item_count += item.quantity
        subtotal += line
    return {"items": items, "item_count": item_count, "subtotal_cents": subtotal}


def cart_lines(db: Session, session_token: str) -> list[tuple[CartItem, Book]]:
    return db.execute(
        select(CartItem, Book)
        .join(Book, Book.id == CartItem.book_id)
        .where(CartItem.session_token == session_token)
        .order_by(CartItem.book_id.asc())
    ).all()


def add_item(db: Session, session_token: str, book_id, quantity) -> dict:
    if isinstance(book_id, bool) or not isinstance(book_id, int):
        raise ApiError(422, "validation_error", "book_id 必须是整数", {"fields": ["book_id"]})
    quantity = _parse_quantity(quantity)
    book = db.get(Book, book_id)
    if book is None or not book.active:
        raise ApiError(404, "book_not_found", "该图书暂不可购买")
    current = db.get(CartItem, (session_token, book_id))
    new_qty = (current.quantity if current is not None else 0) + quantity
    if new_qty > MAX_QTY:
        raise ApiError(422, "validation_error", f"单本图书最多购买 {MAX_QTY} 本", {"fields": ["quantity"]})
    available = max(0, int(book.stock) - int(book.reserved))
    if new_qty > available:
        raise ApiError(
            409,
            "insufficient_stock",
            "库存不足，请调整数量",
            {"items": [{"book_id": book_id, "requested": new_qty, "available": available}]},
        )
    if current is not None:
        current.quantity = new_qty
    else:
        db.add(CartItem(session_token=session_token, book_id=book_id, quantity=new_qty, added_at=utcnow()))
    db.flush()
    return cart_payload(db, session_token)


def set_item(db: Session, session_token: str, book_id: int, quantity) -> dict:
    quantity = _parse_quantity(quantity)
    current = db.get(CartItem, (session_token, book_id))
    if current is None:
        raise ApiError(404, "cart_item_not_found", "购物车中没有这本图书")
    book = db.get(Book, book_id)
    available = max(0, int(book.stock) - int(book.reserved)) if book is not None else 0
    if quantity > available:
        raise ApiError(
            409,
            "insufficient_stock",
            "库存不足，请调整数量",
            {"items": [{"book_id": book_id, "requested": quantity, "available": available}]},
        )
    current.quantity = quantity
    db.flush()
    return cart_payload(db, session_token)


def remove_item(db: Session, session_token: str, book_id: int) -> dict:
    db.execute(delete(CartItem).where(CartItem.session_token == session_token, CartItem.book_id == book_id))
    db.flush()
    return cart_payload(db, session_token)

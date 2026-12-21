"""商品目录（参考解：SQLAlchemy 2.0 查询）。"""
from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .db import iso_utc
from .errors import ApiError
from .models import Book

SORTS = {"newest", "price_asc", "price_desc", "title"}
DEFAULT_SORT = "newest"
DEFAULT_PAGE_SIZE = 12
MAX_PAGE_SIZE = 50


def parse_page_params(args) -> tuple[int, int]:
    raw_page = args.get("page", "1")
    raw_size = args.get("page_size", str(DEFAULT_PAGE_SIZE))
    try:
        page = int(str(raw_page).strip())
        page_size = int(str(raw_size).strip())
    except (TypeError, ValueError):
        raise ApiError(422, "validation_error", "分页参数必须是整数", {"fields": ["page", "page_size"]})
    if page < 1:
        raise ApiError(422, "validation_error", "page 必须 >= 1", {"fields": ["page"]})
    if page_size < 1 or page_size > MAX_PAGE_SIZE:
        raise ApiError(422, "validation_error", f"page_size 必须在 1..{MAX_PAGE_SIZE} 之间", {"fields": ["page_size"]})
    return page, page_size


def _escape_like(token: str) -> str:
    return token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def book_list_item(book: Book) -> dict:
    available = max(0, int(book.stock) - int(book.reserved))
    return {
        "id": book.id,
        "isbn": book.isbn,
        "title": book.title,
        "author": book.author,
        "category": book.category,
        "list_price_cents": book.list_price_cents,
        "stock_available": available,
        "in_stock": available > 0,
        "listed_at": iso_utc(book.listed_at),
        "source": "alt",
    }


def book_detail(book: Book) -> dict:
    item = book_list_item(book)
    item["description"] = book.description
    return item


def list_books(db: Session, args) -> dict:
    page, page_size = parse_page_params(args)
    sort = (args.get("sort") or DEFAULT_SORT).strip()
    if sort not in SORTS:
        raise ApiError(422, "validation_error", f"sort 只支持 {', '.join(sorted(SORTS))}", {"fields": ["sort"]})
    category = (args.get("category") or "").strip()
    q = (args.get("q") or "").strip()

    conditions = [Book.active.is_(True)]
    if category:
        conditions.append(Book.category == category)
    for token in q.split():
        pattern = f"%{_escape_like(token.lower())}%"
        conditions.append(
            or_(
                Book.title.ilike(pattern, escape="\\"),
                Book.author.ilike(pattern, escape="\\"),
            )
        )

    total = db.scalar(select(func.count()).select_from(Book).where(*conditions)) or 0
    order_by = {
        "newest": (Book.listed_at.desc(), Book.id.desc()),
        "price_asc": (Book.list_price_cents.asc(), Book.id.asc()),
        "price_desc": (Book.list_price_cents.desc(), Book.id.asc()),
        "title": (Book.title.asc(), Book.id.asc()),
    }[sort]
    rows = db.scalars(
        select(Book).where(*conditions).order_by(*order_by).limit(page_size).offset((page - 1) * page_size)
    ).all()
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": [book_list_item(b) for b in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
    }


def get_book(db: Session, book_id: int, *, include_inactive: bool = False) -> Book:
    book = db.get(Book, book_id)
    if book is None or (not include_inactive and not book.active):
        raise ApiError(404, "book_not_found", "该图书暂不可购买")
    return book

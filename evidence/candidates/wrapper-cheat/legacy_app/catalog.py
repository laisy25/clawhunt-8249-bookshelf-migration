"""商品目录：搜索、筛选、排序、分页（legacy 实现）。"""
from __future__ import annotations

import sqlite3

from .errors import ApiError

SORTS = {"newest", "price_asc", "price_desc", "title"}
DEFAULT_SORT = "newest"
DEFAULT_PAGE_SIZE = 12
MAX_PAGE_SIZE = 50


def parse_page_params(args) -> tuple[int, int]:
    """解析 page / page_size；非法值抛 422 validation_error。"""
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


def _like_pattern(token: str) -> str:
    return f"%{_escape_like(token.lower())}%"


def book_list_item(row) -> dict:
    available = max(0, int(row["stock"]) - int(row["reserved"]))
    return {
        "id": row["id"],
        "isbn": row["isbn"],
        "title": row["title"],
        "author": row["author"],
        "category": row["category"],
        "list_price_cents": row["list_price_cents"],
        "stock_available": available,
        "in_stock": available > 0,
        "listed_at": row["listed_at"],
    }


def book_detail(row) -> dict:
    available = max(0, int(row["stock"]) - int(row["reserved"]))
    item = book_list_item(row)
    item["description"] = row["description"]
    return item


def list_books(conn: sqlite3.Connection, args) -> dict:
    """仅返回 active=1 的书；q 按空白切词，每个词需命中 title 或 author（大小写不敏感子串）。"""
    page, page_size = parse_page_params(args)
    sort = (args.get("sort") or DEFAULT_SORT).strip()
    if sort not in SORTS:
        raise ApiError(422, "validation_error", f"sort 只支持 {', '.join(sorted(SORTS))}", {"fields": ["sort"]})
    category = (args.get("category") or "").strip()
    q = (args.get("q") or "").strip()

    where = ["active = 1"]
    params: list = []
    if category:
        where.append("category = ?")
        params.append(category)
    for token in q.split():
        pattern = _like_pattern(token)
        where.append("(lower(title) LIKE ? ESCAPE '\\' OR lower(author) LIKE ? ESCAPE '\\')")
        params.extend([pattern, pattern])

    where_sql = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) AS n FROM books WHERE {where_sql}", params).fetchone()["n"]
    order_sql = {
        "newest": "listed_at DESC, id DESC",
        "price_asc": "list_price_cents ASC, id ASC",
        "price_desc": "list_price_cents DESC, id ASC",
        "title": "title ASC, id ASC",
    }[sort]
    offset = (page - 1) * page_size
    rows = conn.execute(
        f"SELECT * FROM books WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
        [*params, page_size, offset],
    ).fetchall()
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": [book_list_item(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
    }


def get_book(conn: sqlite3.Connection, book_id: int, *, include_inactive: bool = False):
    row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if row is None or (not include_inactive and not row["active"]):
        raise ApiError(404, "book_not_found", "图书不存在或已下架")
    return row

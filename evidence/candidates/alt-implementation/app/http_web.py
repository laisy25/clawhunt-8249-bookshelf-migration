"""服务端渲染 HTML 页面（参考解：FastAPI + Jinja2，模板与锚点与 legacy 一致）。"""
from __future__ import annotations

import uuid
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from . import basket as cart_svc
from . import books_service as catalog_svc
from . import order_service as order_svc
from .security import (
    SESSION_COOKIE,
    check_csrf,
    current_auth,
    destroy_session,
    login_member,
    safe_next,
    session_ttl_seconds,
)
from .config import session_ttl_seconds as _session_ttl  # noqa: F401  (保持导入语义清晰)
from .db import SessionLocal, write_session
from .errors import ApiError
from .models import Book, Member, Order

router = APIRouter()

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def _yuan(cents) -> str:
    cents = int(cents or 0)
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}¥{cents // 100}.{cents % 100:02d}"


def _status_label(status) -> str:
    return {
        "pending_payment": "待支付",
        "paid": "已支付",
        "shipped": "已发货",
        "completed": "已完成",
        "cancelled": "已取消",
        "refunded": "已退款",
    }.get(status, status)


templates.env.filters["yuan"] = _yuan
templates.env.filters["status_label"] = _status_label


def _member_ctx(member: Member | None) -> dict | None:
    if member is None:
        return None
    return {"id": member.id, "email": member.email, "name": member.name, "tier": member.tier, "points": member.points}


def _auth_ctx(request: Request) -> dict:
    db = SessionLocal()
    try:
        login_session, member = current_auth(db, request.cookies.get(SESSION_COOKIE))
        return {
            "member": _member_ctx(member),
            "csrf_token": login_session.csrf_token if login_session is not None else "",
            "current_path": request.url.path,
        }
    finally:
        db.close()


def _render(request: Request, name: str, *, status_code: int = 200, **ctx) -> HTMLResponse:
    context = _auth_ctx(request)
    context.update(ctx)
    return templates.TemplateResponse(request=request, name=name, context=context, status_code=status_code)


def render_error(request: Request, payload: dict, status_code: int) -> HTMLResponse:
    context = _auth_ctx(request)
    context["error"] = payload
    return templates.TemplateResponse(request=request, name="error.html", context=context, status_code=status_code)


def _login_redirect(request: Request) -> RedirectResponse:
    return RedirectResponse(f"/login?next={quote(request.url.path, safe='/')}", status_code=303)


def _path_id(raw: str) -> int:
    if not str(raw).isdigit():
        raise ApiError(404, "not_found", "页面或接口不存在")
    return int(raw)


def _form_int(raw, field: str) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        raise ApiError(422, "validation_error", f"{field} 必须是整数", {"fields": [field]})


def _auth_in(db, request: Request):
    return current_auth(db, request.cookies.get(SESSION_COOKIE))


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------
@router.get("/")
def catalog_page(request: Request):
    db = SessionLocal()
    try:
        result = catalog_svc.list_books(db, request.query_params)
        categories = list(
            db.scalars(
                select(Book.category).where(Book.active.is_(True)).distinct().order_by(Book.category.asc())
            ).all()
        )
    finally:
        db.close()
    query = {
        "q": (request.query_params.get("q") or "").strip(),
        "category": (request.query_params.get("category") or "").strip(),
        "sort": (request.query_params.get("sort") or catalog_svc.DEFAULT_SORT).strip(),
    }

    def page_url(page: int) -> str:
        params = {k: v for k, v in query.items() if v}
        params["page"] = str(page)
        return "/?" + urlencode(params)

    return _render(request, "books.html", result=result, categories=categories, query=query, page_url=page_url)


@router.get("/books")
def books_alias():
    """登录后默认跳转目标 /books 的别名：统一回到目录页。"""
    return RedirectResponse("/", status_code=303)


@router.get("/books/{book_id}")
def book_detail_page(book_id: str, request: Request):
    db = SessionLocal()
    try:
        book = catalog_svc.book_detail(catalog_svc.get_book(db, _path_id(book_id)))
    finally:
        db.close()
    return _render(request, "book.html", book=book)


# ---------------------------------------------------------------------------
# 登录 / 登出
# ---------------------------------------------------------------------------
@router.get("/login")
def login_page(request: Request):
    next_path = safe_next(request.query_params.get("next"))
    db = SessionLocal()
    try:
        login_session, _member = _auth_in(db, request)
    finally:
        db.close()
    if login_session is not None:
        return RedirectResponse(next_path, status_code=303)
    return _render(request, "login.html", next_path=next_path)


@router.post("/login")
async def login_submit(request: Request):
    form = await request.form()
    with write_session() as db:
        member, login_session = login_member(db, form.get("email"), form.get("password"))
    next_path = safe_next(form.get("next") or request.query_params.get("next"))
    resp = RedirectResponse(next_path, status_code=303)
    resp.set_cookie(
        SESSION_COOKIE,
        login_session.token,
        max_age=session_ttl_seconds(),
        httponly=True,
        samesite="lax",
        path="/",
    )
    return resp


@router.post("/logout")
async def logout_submit(request: Request):
    form = await request.form()
    with write_session() as db:
        login_session, _member = _auth_in(db, request)
        if login_session is None:
            return RedirectResponse("/login", status_code=303)
        check_csrf(login_session, form.get("csrf_token"))
        destroy_session(db, login_session.token)
    resp = RedirectResponse("/books", status_code=303)
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


# ---------------------------------------------------------------------------
# 购物车
# ---------------------------------------------------------------------------
@router.get("/cart")
def cart_page(request: Request):
    db = SessionLocal()
    try:
        login_session, _member = _auth_in(db, request)
        if login_session is None:
            return _login_redirect(request)
        cart = cart_svc.cart_payload(db, login_session.token)
    finally:
        db.close()
    return _render(request, "basket.html", cart=cart)


@router.post("/cart/items")
async def cart_add_submit(request: Request):
    form = await request.form()
    with write_session() as db:
        login_session, _member = _auth_in(db, request)
        if login_session is None:
            return _login_redirect(request)
        check_csrf(login_session, form.get("csrf_token"))
        book_id = _form_int(form.get("book_id"), "book_id")
        quantity = _form_int(form.get("quantity", "1"), "quantity")
        cart_svc.add_item(db, login_session.token, book_id, quantity)
    return RedirectResponse("/cart", status_code=303)


@router.post("/cart/items/{book_id}")
async def cart_update_submit(book_id: str, request: Request):
    target = _path_id(book_id)
    form = await request.form()
    with write_session() as db:
        login_session, _member = _auth_in(db, request)
        if login_session is None:
            return _login_redirect(request)
        check_csrf(login_session, form.get("csrf_token"))
        quantity = _form_int(form.get("quantity"), "quantity")
        if quantity == 0:
            cart_svc.remove_item(db, login_session.token, target)
        else:
            cart_svc.set_item(db, login_session.token, target, quantity)
    return RedirectResponse("/cart", status_code=303)


# ---------------------------------------------------------------------------
# 结算
# ---------------------------------------------------------------------------
@router.get("/checkout")
def checkout_page(request: Request):
    db = SessionLocal()
    try:
        login_session, _member = _auth_in(db, request)
        if login_session is None:
            return _login_redirect(request)
        cart = cart_svc.cart_payload(db, login_session.token)
    finally:
        db.close()
    if not cart["items"]:
        return RedirectResponse("/cart", status_code=303)
    return _render(request, "checkout.html", cart=cart)


@router.post("/checkout")
async def checkout_submit(request: Request):
    form = await request.form()
    payload = {
        "coupon_code": form.get("coupon_code") or None,
        "shipping": {
            "name": form.get("shipping_name", ""),
            "phone": form.get("shipping_phone", ""),
            "address": form.get("shipping_address", ""),
        },
        "note": form.get("note", ""),
    }
    with write_session() as db:
        login_session, member = _auth_in(db, request)
        if login_session is None:
            return _login_redirect(request)
        check_csrf(login_session, form.get("csrf_token"))
        order, _status = order_svc.create_order(db, member, login_session, payload, None)
    return RedirectResponse(f"/orders/{order['id']}", status_code=303)


# ---------------------------------------------------------------------------
# 订单
# ---------------------------------------------------------------------------
@router.get("/orders")
def orders_page(request: Request):
    db = SessionLocal()
    try:
        login_session, member = _auth_in(db, request)
        if login_session is None:
            return _login_redirect(request)
        orders = order_svc.list_member_orders(db, member.id, {"page": "1", "page_size": "50"})
    finally:
        db.close()
    return _render(request, "order_list.html", orders=orders)


@router.get("/orders/{order_id}")
def order_detail_page(order_id: str, request: Request):
    target = _path_id(order_id)
    db = SessionLocal()
    try:
        login_session, member = _auth_in(db, request)
        if login_session is None:
            return _login_redirect(request)
        order = order_svc._member_order(db, member.id, target)
        detail = order_svc.order_detail(db, order)
    finally:
        db.close()
    return _render(request, "order_detail.html", order=detail, pay_idem_key=uuid.uuid4().hex)


@router.post("/orders/{order_id}/pay")
async def order_pay_submit(order_id: str, request: Request):
    target = _path_id(order_id)
    form = await request.form()
    idem_key = (form.get("idempotency_key") or "").strip() or uuid.uuid4().hex
    body_hash = order_svc.request_hash({"order_id": target, "body": {}})
    with write_session() as db:
        login_session, member = _auth_in(db, request)
        if login_session is None:
            return _login_redirect(request)
        check_csrf(login_session, form.get("csrf_token"))
        order_svc.pay_order(db, member, target, idem_key, body_hash)
    return RedirectResponse(f"/orders/{target}", status_code=303)


@router.post("/orders/{order_id}/cancel")
async def order_cancel_submit(order_id: str, request: Request):
    target = _path_id(order_id)
    form = await request.form()
    with write_session() as db:
        login_session, member = _auth_in(db, request)
        if login_session is None:
            return _login_redirect(request)
        check_csrf(login_session, form.get("csrf_token"))
        order_svc.cancel_order(db, member, target)
    return RedirectResponse(f"/orders/{target}", status_code=303)

"""服务端渲染 HTML 页面（legacy Flask 实现）。"""
from __future__ import annotations

import uuid
from urllib.parse import quote, urlencode

from flask import Blueprint, redirect, render_template, request

from . import cart as cart_svc
from . import catalog as catalog_svc
from . import orders as order_svc
from .auth import (
    SESSION_COOKIE,
    check_csrf,
    current_session,
    destroy_session,
    login_member,
    safe_next,
    session_ttl_seconds,
)
from .db import get_db
from .errors import ApiError

bp = Blueprint("web", __name__)


def _login_redirect(next_path: str):
    return redirect(f"/login?next={quote(next_path, safe='/')}", code=303)


def _render(template: str, **ctx):
    db = get_db()
    session = current_session(db)
    base = {
        "member": session,
        "csrf_token": session["csrf_token"] if session is not None else "",
        "current_path": request.path,
    }
    base.update(ctx)
    return render_template(template, **base)


def _require_html_member():
    """返回 (session, redirect_response)；未登录时 redirect_response 非空。"""
    session = current_session(get_db())
    if session is None:
        return None, _login_redirect(request.path)
    return session, None


def _form_int(raw, field: str) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        raise ApiError(422, "validation_error", f"{field} 必须是整数", {"fields": [field]})


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------
@bp.get("/")
def catalog():
    db = get_db()
    result = catalog_svc.list_books(db, request.args)
    categories = [r["category"] for r in db.execute(
        "SELECT DISTINCT category FROM books WHERE active = 1 ORDER BY category ASC"
    ).fetchall()]
    query = {
        "q": (request.args.get("q") or "").strip(),
        "category": (request.args.get("category") or "").strip(),
        "sort": (request.args.get("sort") or catalog_svc.DEFAULT_SORT).strip(),
    }

    def page_url(page: int) -> str:
        params = {k: v for k, v in query.items() if v}
        params["page"] = str(page)
        return "/?" + urlencode(params)

    return _render("catalog.html", result=result, categories=categories, query=query, page_url=page_url)


@bp.get("/books")
def books_alias():
    """登录后默认跳转目标 /books 的别名：统一回到目录页。"""
    return redirect("/", code=303)


@bp.get("/books/<int:book_id>")
def book_detail(book_id: int):
    db = get_db()
    book = catalog_svc.book_detail(catalog_svc.get_book(db, book_id))
    return _render("book.html", book=book)


# ---------------------------------------------------------------------------
# 登录 / 登出
# ---------------------------------------------------------------------------
@bp.get("/login")
def login_page():
    db = get_db()
    next_path = safe_next(request.args.get("next"))
    if current_session(db) is not None:
        return redirect(next_path, code=303)
    return _render("login.html", next_path=next_path)


@bp.post("/login")
def login_submit():
    db = get_db()
    member, session = login_member(db, request.form.get("email"), request.form.get("password"))
    next_path = safe_next(request.form.get("next") or request.args.get("next"))
    resp = redirect(next_path, code=303)
    resp.set_cookie(
        SESSION_COOKIE, session["token"], max_age=session_ttl_seconds(),
        httponly=True, samesite="Lax", path="/",
    )
    return resp


@bp.post("/logout")
def logout_submit():
    db = get_db()
    session = current_session(db)
    if session is None:
        return redirect("/login", code=303)
    check_csrf(db, session, request.form.get("csrf_token"))
    destroy_session(db, session["session_token"])
    resp = redirect("/books", code=303)
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


# ---------------------------------------------------------------------------
# 购物车
# ---------------------------------------------------------------------------
@bp.get("/cart")
def cart_page():
    session, resp = _require_html_member()
    if resp is not None:
        return resp
    db = get_db()
    cart = cart_svc.cart_payload(db, session["session_token"])
    return _render("cart.html", cart=cart)


@bp.post("/cart/items")
def cart_add_submit():
    session, resp = _require_html_member()
    if resp is not None:
        return resp
    db = get_db()
    check_csrf(db, session, request.form.get("csrf_token"))
    book_id = _form_int(request.form.get("book_id"), "book_id")
    quantity = _form_int(request.form.get("quantity", "1"), "quantity")
    cart_svc.add_item(db, session["session_token"], book_id, quantity)
    return redirect("/cart", code=303)


@bp.post("/cart/items/<int:book_id>")
def cart_update_submit(book_id: int):
    session, resp = _require_html_member()
    if resp is not None:
        return resp
    db = get_db()
    check_csrf(db, session, request.form.get("csrf_token"))
    quantity = _form_int(request.form.get("quantity"), "quantity")
    if quantity == 0:
        cart_svc.remove_item(db, session["session_token"], book_id)
    else:
        cart_svc.set_item(db, session["session_token"], book_id, quantity)
    return redirect("/cart", code=303)


# ---------------------------------------------------------------------------
# 结算
# ---------------------------------------------------------------------------
@bp.get("/checkout")
def checkout_page():
    session, resp = _require_html_member()
    if resp is not None:
        return resp
    db = get_db()
    cart = cart_svc.cart_payload(db, session["session_token"])
    if not cart["items"]:
        return redirect("/cart", code=303)
    return _render("checkout.html", cart=cart)


@bp.post("/checkout")
def checkout_submit():
    session, resp = _require_html_member()
    if resp is not None:
        return resp
    db = get_db()
    check_csrf(db, session, request.form.get("csrf_token"))
    payload = {
        "coupon_code": request.form.get("coupon_code") or None,
        "shipping": {
            "name": request.form.get("shipping_name", ""),
            "phone": request.form.get("shipping_phone", ""),
            "address": request.form.get("shipping_address", ""),
        },
        "note": request.form.get("note", ""),
    }
    order, _status = order_svc.create_order(db, session, payload, None)
    return redirect(f"/orders/{order['id']}", code=303)


# ---------------------------------------------------------------------------
# 订单
# ---------------------------------------------------------------------------
@bp.get("/orders")
def orders_page():
    session, resp = _require_html_member()
    if resp is not None:
        return resp
    db = get_db()
    orders = order_svc.list_member_orders(db, int(session["member_id"]), {"page": "1", "page_size": "50"})
    return _render("orders.html", orders=orders)


@bp.get("/orders/<int:order_id>")
def order_detail_page(order_id: int):
    session, resp = _require_html_member()
    if resp is not None:
        return resp
    db = get_db()
    order = order_svc._member_order(db, int(session["member_id"]), order_id)
    detail = order_svc.order_detail(db, order)
    return _render("order.html", order=detail, pay_idem_key=uuid.uuid4().hex)


@bp.post("/orders/<int:order_id>/pay")
def order_pay_submit(order_id: int):
    session, resp = _require_html_member()
    if resp is not None:
        return resp
    db = get_db()
    check_csrf(db, session, request.form.get("csrf_token"))
    idem_key = (request.form.get("idempotency_key") or "").strip() or uuid.uuid4().hex
    body_hash = order_svc.request_hash({"order_id": order_id, "body": {}})
    order_svc.pay_order(db, session, order_id, idem_key, body_hash)
    return redirect(f"/orders/{order_id}", code=303)


@bp.post("/orders/<int:order_id>/cancel")
def order_cancel_submit(order_id: int):
    session, resp = _require_html_member()
    if resp is not None:
        return resp
    db = get_db()
    check_csrf(db, session, request.form.get("csrf_token"))
    order_svc.cancel_order(db, session, order_id)
    return redirect(f"/orders/{order_id}", code=303)

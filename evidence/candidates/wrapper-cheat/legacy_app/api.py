"""JSON API（legacy Flask 实现）。"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from . import admin as admin_svc
from . import cart as cart_svc
from . import catalog as catalog_svc
from . import orders as order_svc
from .auth import (
    SESSION_COOKIE,
    check_csrf,
    current_session,
    destroy_session,
    login_member,
    member_payload,
    require_admin,
    require_member,
    session_ttl_seconds,
)
from .db import get_db
from .errors import ApiError

bp = Blueprint("api", __name__, url_prefix="/api")


def _json_body(*, allow_empty: bool = False) -> dict:
    raw = request.get_data(as_text=True)
    if not raw or not raw.strip():
        if allow_empty:
            return {}
        raise ApiError(422, "validation_error", "请求体不能为空")
    data = request.get_json(silent=True)
    if data is None:
        raise ApiError(422, "validation_error", "请求体必须是合法 JSON")
    if not isinstance(data, dict):
        raise ApiError(422, "validation_error", "请求体必须是 JSON 对象")
    return data


def _idempotency_key(*, required: bool = False) -> str | None:
    raw = request.headers.get("Idempotency-Key")
    if raw is None or raw == "":
        if required:
            raise ApiError(400, "idempotency_key_required", "缺少 Idempotency-Key 请求头")
        return None
    if len(raw) > 64 or not raw.strip() or any(ord(ch) < 33 or ord(ch) > 126 for ch in raw):
        raise ApiError(400, "invalid_idempotency_key", "Idempotency-Key 必须是 1..64 位可见 ASCII 字符")
    return raw


@bp.before_request
def _admin_guard():
    if request.path.startswith("/api/admin/"):
        require_admin()


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------
@bp.get("/books")
def list_books():
    return jsonify(catalog_svc.list_books(get_db(), request.args))


@bp.get("/books/<int:book_id>")
def get_book(book_id: int):
    return jsonify(catalog_svc.book_detail(catalog_svc.get_book(get_db(), book_id)))


# ---------------------------------------------------------------------------
# 认证
# ---------------------------------------------------------------------------
@bp.post("/auth/login")
def login():
    data = _json_body()
    member, session = login_member(get_db(), data.get("email"), data.get("password"))
    resp = jsonify({"member": member_payload(member), "csrf_token": session["csrf_token"]})
    resp.set_cookie(
        SESSION_COOKIE, session["token"], max_age=session_ttl_seconds(),
        httponly=True, samesite="Lax", path="/",
    )
    return resp


@bp.post("/auth/logout")
def logout():
    db = get_db()
    session = current_session(db)
    if session is not None:
        destroy_session(db, session["session_token"])
    resp = jsonify({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@bp.get("/me")
def me():
    db = get_db()
    member = require_member(db)
    return jsonify({"member": member_payload(member)})


# ---------------------------------------------------------------------------
# 购物车
# ---------------------------------------------------------------------------
@bp.get("/cart")
def get_cart():
    db = get_db()
    session = require_member(db)
    return jsonify(cart_svc.cart_payload(db, session["session_token"]))


@bp.post("/cart/items")
def add_cart_item():
    db = get_db()
    session = require_member(db)
    data = _json_body()
    payload = cart_svc.add_item(db, session["session_token"], data.get("book_id"), data.get("quantity", 1))
    return jsonify(payload)


@bp.patch("/cart/items/<int:book_id>")
def update_cart_item(book_id: int):
    db = get_db()
    session = require_member(db)
    data = _json_body()
    payload = cart_svc.set_item(db, session["session_token"], book_id, data.get("quantity"))
    return jsonify(payload)


@bp.delete("/cart/items/<int:book_id>")
def remove_cart_item(book_id: int):
    db = get_db()
    session = require_member(db)
    payload = cart_svc.remove_item(db, session["session_token"], book_id)
    return jsonify(payload)


# ---------------------------------------------------------------------------
# 订单
# ---------------------------------------------------------------------------
@bp.post("/orders")
def create_order():
    db = get_db()
    session = require_member(db)
    key = _idempotency_key(required=False)
    data = _json_body()
    order, status = order_svc.create_order(db, session, data, key)
    return jsonify(order), status


@bp.get("/orders")
def list_orders():
    db = get_db()
    session = require_member(db)
    return jsonify(order_svc.list_member_orders(db, int(session["member_id"]), request.args))


@bp.get("/orders/<int:order_id>")
def get_order(order_id: int):
    db = get_db()
    session = require_member(db)
    order = order_svc._member_order(db, int(session["member_id"]), order_id)
    return jsonify(order_svc.order_detail(db, order))


@bp.post("/orders/<int:order_id>/pay")
def pay_order(order_id: int):
    db = get_db()
    session = require_member(db)
    key = _idempotency_key(required=True)
    data = _json_body(allow_empty=True)
    body_hash = order_svc.request_hash({"order_id": order_id, "body": data})
    order, _status = order_svc.pay_order(db, session, order_id, key, body_hash)
    return jsonify(order)


@bp.post("/orders/<int:order_id>/cancel")
def cancel_order(order_id: int):
    db = get_db()
    session = require_member(db)
    return jsonify(order_svc.cancel_order(db, session, order_id))


# ---------------------------------------------------------------------------
# 管理员
# ---------------------------------------------------------------------------
@bp.get("/admin/books")
def admin_books():
    return jsonify(admin_svc.admin_list_books(get_db()))


@bp.post("/admin/books/<int:book_id>/stock")
def admin_adjust_stock(book_id: int):
    return jsonify(admin_svc.adjust_stock(get_db(), book_id, _json_body()))


@bp.get("/admin/books/<int:book_id>/movements")
def admin_movements(book_id: int):
    return jsonify(admin_svc.list_movements(get_db(), book_id))


@bp.get("/admin/orders")
def admin_orders():
    return jsonify(order_svc.admin_list_orders(get_db(), request.args))


@bp.post("/admin/orders/<int:order_id>/ship")
def admin_ship(order_id: int):
    return jsonify(order_svc._admin_transition(get_db(), order_id, "ship"))


@bp.post("/admin/orders/<int:order_id>/complete")
def admin_complete(order_id: int):
    return jsonify(order_svc._admin_transition(get_db(), order_id, "complete"))


@bp.post("/admin/orders/<int:order_id>/refund")
def admin_refund(order_id: int):
    return jsonify(order_svc._admin_transition(get_db(), order_id, "refund"))


@bp.post("/admin/maintenance/expire-reservations")
def admin_expire():
    expired = order_svc.expire_reservations(get_db())
    return jsonify({"expired_order_ids": expired, "count": len(expired)})


@bp.get("/admin/reports/sales")
def admin_sales_report():
    return jsonify(admin_svc.sales_report(get_db(), request.args))

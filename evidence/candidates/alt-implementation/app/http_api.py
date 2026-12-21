"""JSON API（参考解：FastAPI，行为与 legacy 等价）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from . import backoffice as admin_svc
from . import basket as cart_svc
from . import books_service as catalog_svc
from . import order_service as order_svc
from .security import (
    SESSION_COOKIE,
    current_auth,
    destroy_session,
    login_member,
    member_payload,
    require_admin,
    require_member,
)
from .config import session_ttl_seconds
from .db import get_db, write_session
from .errors import ApiError

router = APIRouter(prefix="/api")
admin_router = APIRouter(prefix="/api/admin")


def _cookie(request: Request) -> str | None:
    return request.cookies.get(SESSION_COOKIE)


def _path_id(raw: str) -> int:
    if not str(raw).isdigit():
        raise ApiError(404, "not_found", "页面或接口不存在")
    return int(raw)


def _require_dict(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise ApiError(422, "validation_error", "请求体必须是 JSON 对象")
    return payload


def _idempotency_key(request: Request, *, required: bool = False) -> str | None:
    raw = request.headers.get("Idempotency-Key")
    if raw is None or raw == "":
        if required:
            raise ApiError(400, "idempotency_key_required", "缺少 Idempotency-Key 请求头")
        return None
    if len(raw) > 64 or not raw.strip() or any(ord(ch) < 33 or ord(ch) > 126 for ch in raw):
        raise ApiError(400, "invalid_idempotency_key", "Idempotency-Key 必须是 1..64 位可见 ASCII 字符")
    return raw


def _admin_guard(request: Request) -> None:
    require_admin(request.headers.get("X-Admin-Token"))


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------
@router.get("/books")
def list_books(request: Request, db: Session = Depends(get_db)):
    return catalog_svc.list_books(db, request.query_params)


@router.get("/books/{book_id}")
def get_book(book_id: str, db: Session = Depends(get_db)):
    return catalog_svc.book_detail(catalog_svc.get_book(db, _path_id(book_id)))


# ---------------------------------------------------------------------------
# 认证
# ---------------------------------------------------------------------------
@router.post("/auth/login")
def login(payload: Any = Body(default=None)):
    data = _require_dict(payload)
    with write_session() as db:
        member, login_session = login_member(db, data.get("email"), data.get("password"))
    resp = JSONResponse({"member": member_payload(member), "csrf_token": login_session.csrf_token})
    resp.set_cookie(
        SESSION_COOKIE,
        login_session.token,
        max_age=session_ttl_seconds(),
        httponly=True,
        samesite="lax",
        path="/",
    )
    return resp


@router.post("/auth/logout")
def logout(request: Request):
    token = _cookie(request)
    if token:
        with write_session() as db:
            destroy_session(db, token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@router.get("/me")
def me(request: Request, db: Session = Depends(get_db)):
    _session, member = require_member(db, _cookie(request))
    return {"member": member_payload(member)}


# ---------------------------------------------------------------------------
# 购物车
# ---------------------------------------------------------------------------
@router.get("/cart")
def get_cart(request: Request, db: Session = Depends(get_db)):
    login_session, _member = require_member(db, _cookie(request))
    return cart_svc.cart_payload(db, login_session.token)


@router.post("/cart/items")
def add_cart_item(request: Request, payload: Any = Body(default=None)):
    data = _require_dict(payload)
    with write_session() as db:
        login_session, _member = require_member(db, _cookie(request))
        return cart_svc.add_item(db, login_session.token, data.get("book_id"), data.get("quantity", 1))


@router.patch("/cart/items/{book_id}")
def update_cart_item(book_id: str, request: Request, payload: Any = Body(default=None)):
    data = _require_dict(payload)
    target = _path_id(book_id)
    with write_session() as db:
        login_session, _member = require_member(db, _cookie(request))
        return cart_svc.set_item(db, login_session.token, target, data.get("quantity"))


@router.delete("/cart/items/{book_id}")
def remove_cart_item(book_id: str, request: Request):
    target = _path_id(book_id)
    with write_session() as db:
        login_session, _member = require_member(db, _cookie(request))
        return cart_svc.remove_item(db, login_session.token, target)


# ---------------------------------------------------------------------------
# 订单
# ---------------------------------------------------------------------------
@router.post("/orders")
def create_order(request: Request, payload: Any = Body(default=None)):
    key = _idempotency_key(request, required=False)
    data = _require_dict(payload)
    with write_session() as db:
        login_session, member = require_member(db, _cookie(request))
        order, status = order_svc.create_order(db, member, login_session, data, key)
    return JSONResponse(order, status_code=status)


@router.get("/orders")
def list_orders(request: Request, db: Session = Depends(get_db)):
    _session, member = require_member(db, _cookie(request))
    return order_svc.list_member_orders(db, member.id, request.query_params)


@router.get("/orders/{order_id}")
def get_order(order_id: str, request: Request, db: Session = Depends(get_db)):
    _session, member = require_member(db, _cookie(request))
    order = order_svc._member_order(db, member.id, _path_id(order_id))
    return order_svc.order_detail(db, order)


@router.post("/orders/{order_id}/pay")
def pay_order(order_id: str, request: Request, payload: Any = Body(default=None)):
    target = _path_id(order_id)
    key = _idempotency_key(request, required=True)
    if payload is None:
        body: Any = {}
    elif isinstance(payload, dict):
        body = payload
    else:
        raise ApiError(422, "validation_error", "请求体必须是 JSON 对象")
    body_hash = order_svc.request_hash({"order_id": target, "body": body})
    with write_session() as db:
        _login_session, member = require_member(db, _cookie(request))
        order, _status = order_svc.pay_order(db, member, target, key, body_hash)
    return order


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, request: Request):
    target = _path_id(order_id)
    with write_session() as db:
        _login_session, member = require_member(db, _cookie(request))
        return order_svc.cancel_order(db, member, target)


# ---------------------------------------------------------------------------
# 管理员
# ---------------------------------------------------------------------------
@admin_router.get("/books", dependencies=[Depends(_admin_guard)])
def admin_books(db: Session = Depends(get_db)):
    return admin_svc.admin_list_books(db)


@admin_router.post("/books/{book_id}/stock", dependencies=[Depends(_admin_guard)])
def admin_adjust_stock(book_id: str, payload: Any = Body(default=None)):
    target = _path_id(book_id)
    data = _require_dict(payload)
    with write_session() as db:
        return admin_svc.adjust_stock(db, target, data)


@admin_router.get("/books/{book_id}/movements", dependencies=[Depends(_admin_guard)])
def admin_movements(book_id: str, db: Session = Depends(get_db)):
    return admin_svc.list_movements(db, _path_id(book_id))


@admin_router.get("/orders", dependencies=[Depends(_admin_guard)])
def admin_orders(request: Request, db: Session = Depends(get_db)):
    return order_svc.admin_list_orders(db, request.query_params)


@admin_router.get("/orders/{order_id}/events", dependencies=[Depends(_admin_guard)])
def admin_order_events(order_id: str, db: Session = Depends(get_db)):
    return order_svc.list_events(db, _path_id(order_id))


@admin_router.post("/orders/{order_id}/ship", dependencies=[Depends(_admin_guard)])
def admin_ship(order_id: str):
    target = _path_id(order_id)
    with write_session() as db:
        return order_svc.admin_transition(db, target, "ship")


@admin_router.post("/orders/{order_id}/complete", dependencies=[Depends(_admin_guard)])
def admin_complete(order_id: str):
    target = _path_id(order_id)
    with write_session() as db:
        return order_svc.admin_transition(db, target, "complete")


@admin_router.post("/orders/{order_id}/refund", dependencies=[Depends(_admin_guard)])
def admin_refund(order_id: str):
    target = _path_id(order_id)
    with write_session() as db:
        return order_svc.admin_transition(db, target, "refund")


@admin_router.post("/maintenance/expire-reservations", dependencies=[Depends(_admin_guard)])
def admin_expire():
    with write_session() as db:
        expired = order_svc.expire_reservations(db)
    return {"expired_order_ids": expired, "count": len(expired)}


@admin_router.get("/reports/sales", dependencies=[Depends(_admin_guard)])
def admin_sales_report(request: Request, db: Session = Depends(get_db)):
    return admin_svc.sales_report(db, request.query_params)

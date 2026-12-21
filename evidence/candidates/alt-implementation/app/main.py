"""FastAPI 应用入口（参考解）：`uvicorn app.main:app`。"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import http_api as api, http_web as web
from .db import SessionLocal, iso_utc, utcnow
from .errors import ApiError, error_envelope

app = FastAPI(
    title="拾页书店 · 订单与库存系统",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


def _wants_json(request: Request) -> bool:
    path = request.url.path
    return path.startswith("/api/") or path == "/healthz"


@app.exception_handler(ApiError)
async def _handle_api_error(request: Request, exc: ApiError):
    if _wants_json(request):
        return JSONResponse({"error": exc.payload()}, status_code=exc.status)
    return web.render_error(request, exc.payload(), exc.status)


@app.exception_handler(RequestValidationError)
async def _handle_validation_error(request: Request, _exc: RequestValidationError):
    payload = {"code": "validation_error", "message": "请求参数校验失败"}
    if _wants_json(request):
        return JSONResponse({"error": payload}, status_code=422)
    return web.render_error(request, payload, 422)


@app.exception_handler(StarletteHTTPException)
async def _handle_http_exception(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        payload = {"code": "not_found", "message": "页面或接口不存在"}
    elif exc.status_code == 405:
        payload = {"code": "method_not_allowed", "message": "请求方法不被允许"}
    else:
        payload = {"code": "http_error", "message": str(exc.detail)}
    if _wants_json(request):
        return JSONResponse({"error": payload}, status_code=exc.status_code)
    return web.render_error(request, payload, exc.status_code)


@app.exception_handler(Exception)
async def _handle_unexpected(request: Request, exc: Exception):
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    payload = {"code": "internal_error", "message": "服务内部错误"}
    if _wants_json(request):
        return JSONResponse({"error": payload}, status_code=500)
    return web.render_error(request, payload, 500)


@app.get("/healthz")
def healthz():
    try:
        db = SessionLocal()
        try:
            db.execute(text("SELECT 1"))
        finally:
            db.close()
    except Exception:
        return JSONResponse(
            {"status": "degraded", "db": "error", "time": iso_utc(utcnow())}, status_code=503
        )
    return {"status": "ok", "db": "ok", "time": iso_utc(utcnow()), "impl": "alt"}


app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")
app.include_router(api.router)
app.include_router(api.admin_router)
app.include_router(web.router)

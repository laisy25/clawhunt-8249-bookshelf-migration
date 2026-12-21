"""不完整实现：只保留 JSON API，没有 HTML 页面与静态资源。"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import api
from .db import SessionLocal, iso_utc, utcnow
from .errors import ApiError

app = FastAPI(title="拾页书店（仅 API）", docs_url=None, redoc_url=None, openapi_url=None)


def _json(payload, status):
    return JSONResponse({"error": payload}, status_code=status)


@app.exception_handler(ApiError)
async def _handle_api_error(request: Request, exc: ApiError):
    return _json(exc.payload(), exc.status)


@app.exception_handler(RequestValidationError)
async def _handle_validation_error(request: Request, _exc):
    return _json({"code": "validation_error", "message": "请求参数校验失败"}, 422)


@app.exception_handler(StarletteHTTPException)
async def _handle_http_exception(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        payload = {"code": "not_found", "message": "页面或接口不存在"}
    elif exc.status_code == 405:
        payload = {"code": "method_not_allowed", "message": "请求方法不被允许"}
    else:
        payload = {"code": "http_error", "message": str(exc.detail)}
    return _json(payload, exc.status_code)


@app.exception_handler(Exception)
async def _handle_unexpected(request: Request, exc: Exception):
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    return _json({"code": "internal_error", "message": "服务内部错误"}, 500)


@app.get("/healthz")
def healthz():
    try:
        db = SessionLocal()
        try:
            db.execute(text("SELECT 1"))
        finally:
            db.close()
    except Exception:
        return JSONResponse({"status": "degraded", "db": "error", "time": iso_utc(utcnow())}, status_code=503)
    return {"status": "ok", "db": "ok", "time": iso_utc(utcnow())}


app.include_router(api.router)
app.include_router(api.admin_router)

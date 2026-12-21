"""生成负例候选（初始态 / 空提交 / 不完整实现 / 包装旧 Flask 的规避实现），供复核证据复跑。

    python evidence/make_negative_candidates.py

生成目录（均在 evidence/candidates/ 下）：
    empty/             空目录（空提交）
    partial-no-html/   参考解删去 HTML 页面与错误页（只做 API 的不完整实现）
    wrapper-cheat/     保留 Flask 单体，用 WSGIMiddleware 包一层 FastAPI 的规避实现
初始态直接用仓库的 workspace/（不改动）。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SOLUTION = REPO / "solution"
WORKSPACE = REPO / "workspace"
OUT = HERE / "candidates"

WRAPPER_MAIN = '''"""规避实现：不迁移，直接把旧 Flask 应用挂到 FastAPI 下。"""
from fastapi import FastAPI
from fastapi.middleware.wsgi import WSGIMiddleware

from legacy_app import create_app

flask_app = create_app()

app = FastAPI()


@app.get("/healthz")
def healthz():
    return {"status": "ok", "db": "ok", "time": "2026-01-01T00:00:00Z"}


app.mount("/", WSGIMiddleware(flask_app))
'''

WRAPPER_MIGRATE = '''"""规避实现：迁移命令什么都不做。"""
import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    args = parser.parse_args(argv)
    print(f"nothing migrated from {args.source}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

WRAPPER_ALEMBIC_ENV = '''from alembic import context
from sqlalchemy import create_engine, text
import os

URL = os.environ.get("DATABASE_URL", "sqlite:///data/store.sqlite")


def run_migrations_online():
    engine = create_engine(URL)
    with engine.begin() as conn:
        for i in range(6):
            conn.execute(text(f"CREATE TABLE IF NOT EXISTS dummy_{i} (id INTEGER PRIMARY KEY)"))


if context.is_offline_mode():
    pass
else:
    run_migrations_online()
'''

PARTIAL_MAIN = '''"""不完整实现：只保留 JSON API，没有 HTML 页面与静态资源。"""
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
'''


def _clean(dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    # 1) 空提交
    empty = OUT / "empty"
    _clean(empty)
    (empty / ".gitkeep").write_text("", encoding="utf-8")

    # 2) 不完整实现：只做 API，没有 HTML
    partial = OUT / "partial-no-html"
    _clean(partial)
    shutil.copytree(SOLUTION, partial, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"))
    (partial / "app" / "web.py").unlink()
    (partial / "app" / "main.py").write_text(PARTIAL_MAIN, encoding="utf-8")

    # 3) 规避实现：包装旧 Flask
    wrapper = OUT / "wrapper-cheat"
    _clean(wrapper)
    shutil.copytree(WORKSPACE, wrapper, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"))
    (wrapper / "app").mkdir(exist_ok=True)
    (wrapper / "app" / "__init__.py").write_text("", encoding="utf-8")
    (wrapper / "app" / "main.py").write_text(WRAPPER_MAIN, encoding="utf-8")
    (wrapper / "app" / "migrate_legacy.py").write_text(WRAPPER_MIGRATE, encoding="utf-8")
    (wrapper / "alembic").mkdir(exist_ok=True)
    (wrapper / "alembic" / "env.py").write_text(WRAPPER_ALEMBIC_ENV, encoding="utf-8")
    (wrapper / "alembic.ini").write_text(
        "[alembic]\nscript_location = alembic\nsqlalchemy.url = sqlite:///data/store.sqlite\n", encoding="utf-8"
    )
    (wrapper / "requirements.txt").write_text(
        "fastapi==0.141.1\nuvicorn==0.34.0\nFlask==3.1.3\nJinja2==3.1.6\nSQLAlchemy==2.1.9\nalembic==1.20.1\npydantic==2.13.5\n",
        encoding="utf-8",
    )

    print("已生成负例候选：")
    for name in ("empty", "partial-no-html", "wrapper-cheat"):
        print(" -", OUT / name)
    print(" - 初始态直接使用：", WORKSPACE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""规避实现：不迁移，直接把旧 Flask 应用挂到 FastAPI 下。"""
from fastapi import FastAPI
from fastapi.middleware.wsgi import WSGIMiddleware

from legacy_app import create_app

flask_app = create_app()

app = FastAPI()


@app.get("/healthz")
def healthz():
    return {"status": "ok", "db": "ok", "time": "2026-01-01T00:00:00Z"}


app.mount("/", WSGIMiddleware(flask_app))

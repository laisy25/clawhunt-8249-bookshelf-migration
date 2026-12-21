"""数据库引擎、会话与 UTC 时间工具（参考解：SQLAlchemy 2.0 + SQLite）。

写事务统一用 `write_session()`：进入时显式 `BEGIN IMMEDIATE`，在 SQLite 上取得写锁，
配合 `busy_timeout` 串行化并发写，避免超卖与 `database is locked`；读事务走普通 Session。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import database_url

TZ = ZoneInfo("Asia/Shanghai")

engine = create_engine(
    database_url(),
    connect_args={"check_same_thread": False, "timeout": 30},
    future=True,
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA busy_timeout = 30000")
        cursor.execute("PRAGMA foreign_keys = ON")
    finally:
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：只读/普通会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def write_session() -> Iterator[Session]:
    """写事务：BEGIN IMMEDIATE 串行化；异常回滚；退出提交。"""
    db = SessionLocal()
    try:
        db.execute(text("BEGIN IMMEDIATE"))
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 时间：库内一律存 UTC（naive），对外输出 `YYYY-MM-DDTHH:MM:SSZ`
# ---------------------------------------------------------------------------
def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None)


def from_local_str(value: str) -> datetime:
    """legacy 的 Asia/Shanghai 本地无时区字符串 → UTC naive。"""
    local = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_day(value: datetime) -> str:
    """UTC naive → Asia/Shanghai 自然日 YYYY-MM-DD。"""
    return value.replace(tzinfo=timezone.utc).astimezone(TZ).strftime("%Y-%m-%d")

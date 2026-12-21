"""配置：全部来自环境变量（应用、Alembic、迁移命令统一口径）。"""
from __future__ import annotations

import os

DEFAULT_DATABASE_URL = "sqlite:///data/store.sqlite"
DEFAULT_ADMIN_TOKEN = "dev-admin-token"
DEFAULT_RESERVATION_TTL_SECONDS = 1800
DEFAULT_SESSION_TTL_SECONDS = 86400


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def admin_token() -> str:
    return os.environ.get("ADMIN_TOKEN", DEFAULT_ADMIN_TOKEN)


def reservation_ttl_seconds() -> int:
    return int(os.environ.get("RESERVATION_TTL_SECONDS", str(DEFAULT_RESERVATION_TTL_SECONDS)))


def session_ttl_seconds() -> int:
    return int(os.environ.get("SESSION_TTL_SECONDS", str(DEFAULT_SESSION_TTL_SECONDS)))

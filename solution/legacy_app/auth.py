"""登录、会话、CSRF 与管理员鉴权（legacy 实现）。"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import timedelta

from flask import request

from .db import fmt_local, now_local, parse_local
from .errors import ApiError

PBKDF2_ITERATIONS = 60000
SESSION_COOKIE = "sid"


def hash_password(password: str, *, iterations: int = PBKDF2_ITERATIONS, salt: bytes | None = None) -> str:
    """PBKDF2-HMAC-SHA256；格式 pbkdf2_sha256$<iter>$<salt_hex>$<hash_hex>。"""
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_hex, hash_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations), dklen=32)
        return hmac.compare_digest(digest.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def session_ttl_seconds() -> int:
    return int(os.environ.get("SESSION_TTL_SECONDS", "86400"))


def reservation_ttl_seconds() -> int:
    return int(os.environ.get("RESERVATION_TTL_SECONDS", "1800"))


def admin_token() -> str:
    return os.environ.get("ADMIN_TOKEN", "dev-admin-token")


def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def login_member(conn: sqlite3.Connection, email, password):
    """校验凭证并新建会话；返回 (member_row, session_row)。"""
    if not isinstance(email, str) or not isinstance(password, str) or not email.strip() or not password:
        raise ApiError(422, "validation_error", "请输入邮箱和密码", {"fields": ["email", "password"]})
    row = conn.execute("SELECT * FROM members WHERE email = ?", (normalize_email(email),)).fetchone()
    if row is None or not verify_password(password, row["password_hash"]):
        raise ApiError(401, "invalid_credentials", "邮箱或密码不正确")
    if not row["active"]:
        raise ApiError(403, "account_disabled", "账号已停用")
    session = create_session(conn, row["id"])
    return row, session


def create_session(conn: sqlite3.Connection, member_id: int):
    token = secrets.token_hex(16)
    csrf = secrets.token_hex(16)
    now = now_local()
    expires = now + timedelta(seconds=session_ttl_seconds())
    conn.execute(
        "INSERT INTO sessions (token, member_id, csrf_token, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
        (token, member_id, csrf, fmt_local(now), fmt_local(expires)),
    )
    return conn.execute("SELECT * FROM sessions WHERE token = ?", (token,)).fetchone()


def current_session(conn: sqlite3.Connection):
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    row = conn.execute(
        "SELECT s.token AS session_token, s.csrf_token, s.expires_at, s.member_id, m.* "
        "FROM sessions s JOIN members m ON m.id = s.member_id WHERE s.token = ?",
        (token,),
    ).fetchone()
    if row is None:
        return None
    if row["expires_at"] <= fmt_local(now_local()):
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        return None
    if not row["active"]:
        return None
    return row


def destroy_session(conn: sqlite3.Connection, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def require_member(conn: sqlite3.Connection):
    row = current_session(conn)
    if row is None:
        raise ApiError(401, "unauthenticated", "请先登录")
    return row


def require_admin() -> None:
    supplied = request.headers.get("X-Admin-Token", "")
    if not supplied or not hmac.compare_digest(supplied, admin_token()):
        raise ApiError(401, "admin_unauthorized", "管理员凭证无效")


def check_csrf(conn: sqlite3.Connection, session_row, supplied: str | None) -> None:
    expected = session_row["csrf_token"] if session_row is not None else ""
    if not supplied or not expected or not hmac.compare_digest(str(supplied), expected):
        raise ApiError(403, "csrf_failed", "CSRF 校验失败，请刷新页面后重试")


def safe_next(raw: str | None, default: str = "/books") -> str:
    """只允许站内绝对路径；拒绝 //host、带 scheme 或反斜杠的跳转。"""
    if not raw or not isinstance(raw, str):
        return default
    value = raw.strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value or "://" in value:
        return default
    if any(ch in value for ch in "\r\n"):
        return default
    return value


def member_payload(row) -> dict:
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "tier": row["tier"],
        "points": row["points"],
        "created_at": row["created_at"],
    }


def safe_next_from_query(conn: sqlite3.Connection) -> str:
    """登录后跳转：优先 next 参数，其次 /books。"""
    return safe_next(request.args.get("next") or request.form.get("next"))

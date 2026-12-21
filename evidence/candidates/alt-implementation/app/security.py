"""认证、会话、CSRF 与管理员鉴权（参考解，行为与 legacy 等价）。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import admin_token, session_ttl_seconds
from .db import utcnow
from .errors import ApiError
from .models import LoginSession, Member

PBKDF2_ITERATIONS = 60000
SESSION_COOKIE = "sid"


def hash_password(password: str, *, iterations: int = PBKDF2_ITERATIONS, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_hex, hash_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations), dklen=32
        )
        return hmac.compare_digest(digest.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def member_payload(member: Member) -> dict:
    from .db import iso_utc

    return {
        "id": member.id,
        "email": member.email,
        "name": member.name,
        "tier": member.tier,
        "points": member.points,
        "created_at": iso_utc(member.created_at),
        "source": "alt",
    }


def login_member(db: Session, email, password):
    if not isinstance(email, str) or not isinstance(password, str) or not email.strip() or not password:
        raise ApiError(422, "validation_error", "请输入邮箱和密码", {"fields": ["email", "password"]})
    member = db.scalars(select(Member).where(Member.email == normalize_email(email))).first()
    if member is None or not verify_password(password, member.password_hash):
        raise ApiError(401, "invalid_credentials", "登录凭证不正确")
    if not member.active:
        raise ApiError(403, "account_disabled", "账号已停用")
    session = create_session(db, member.id)
    return member, session


def create_session(db: Session, member_id: int) -> LoginSession:
    now = utcnow()
    session = LoginSession(
        token=secrets.token_hex(16),
        member_id=member_id,
        csrf_token=secrets.token_hex(16),
        created_at=now,
        expires_at=now + timedelta(seconds=session_ttl_seconds()),
    )
    db.add(session)
    db.flush()
    return session


def current_auth(db: Session, token: str | None):
    """返回 (session, member)；无效/过期/停用返回 (None, None)。"""
    if not token:
        return None, None
    session = db.get(LoginSession, token)
    if session is None:
        return None, None
    if session.expires_at <= utcnow():
        return None, None
    member = db.get(Member, session.member_id)
    if member is None or not member.active:
        return None, None
    return session, member


def require_member(db: Session, token: str | None):
    session, member = current_auth(db, token)
    if session is None:
        raise ApiError(401, "unauthenticated", "请先登录")
    return session, member


def destroy_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(LoginSession).where(LoginSession.token == token))


def require_admin(supplied: str | None) -> None:
    if not supplied or not hmac.compare_digest(supplied, admin_token()):
        raise ApiError(401, "admin_unauthorized", "管理员凭证无效")


def check_csrf(session: LoginSession | None, supplied: str | None) -> None:
    expected = session.csrf_token if session is not None else ""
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

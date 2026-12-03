"""Password hashing (Argon2id), JWT session tokens, and CSRF helpers (SPEC.md §10.1)."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.core.config import Settings

MIN_PASSWORD_LENGTH = 10
_ph = PasswordHasher()


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def create_session_token(
    *,
    user_id: str,
    role: str,
    settings: Settings,
    auth_time: int | None = None,
    auth_version: int = 0,
) -> str:
    now = datetime.now(UTC)
    now_ts = int(now.timestamp())
    session_start = auth_time if auth_time is not None else now_ts
    max_exp = session_start + settings.jwt_absolute_hours * 3600
    idle_exp = int((now + timedelta(minutes=settings.jwt_idle_minutes)).timestamp())
    exp = min(idle_exp, max_exp)
    payload: dict[str, Any] = {
        "sub": user_id,
        "role": role,
        "iat": now_ts,
        "auth_time": session_start,
        "auth_version": auth_version,
        "exp": exp,
    }
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def decode_session_token(token: str, settings: Settings) -> dict[str, Any]:
    return jwt.decode(token, settings.secret_key, algorithms=["HS256"])


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)

"""FastAPI dependencies for DB session, storage, auth, and CSRF verification."""

from __future__ import annotations

import secrets
import uuid

import jwt
from fastapi import Cookie, Depends, Header, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.contracts import UserRole
from app.core.errors import AppError
from app.core.logging import user_id_var
from app.core.security import create_session_token, decode_session_token
from app.db.models import User
from app.db.session import get_db
from app.storage.local import LocalStorageBackend


def get_storage(settings: Settings = Depends(get_settings)) -> LocalStorageBackend:
    return LocalStorageBackend(settings.data_dir)


def get_current_user(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    session_token: str | None = Cookie(default=None, alias="aw_session"),
) -> User:
    if not session_token:
        raise AppError("unauthorized", "Authentication required", status.HTTP_401_UNAUTHORIZED)
    try:
        payload = decode_session_token(session_token, settings)
        user_uuid = uuid.UUID(str(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise AppError(
            "unauthorized", "Invalid or expired session", status.HTTP_401_UNAUTHORIZED
        ) from exc

    user = db.get(User, user_uuid)
    if (
        user is None
        or not user.is_active
        or int(payload.get("auth_version", 0)) != user.auth_version
    ):
        raise AppError(
            "unauthorized", "Account is inactive or missing", status.HTTP_401_UNAUTHORIZED
        )

    user_id_var.set(str(user.id))
    request.state.user_id = str(user.id)

    # Refresh sliding JWT up to absolute session limit
    auth_time = int(payload.get("auth_time", payload.get("iat", 0)))
    refreshed = create_session_token(
        user_id=str(user.id),
        role=user.role,
        settings=settings,
        auth_time=auth_time,
        auth_version=user.auth_version,
    )
    response.set_cookie(
        key=settings.cookie_name,
        value=refreshed,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        csrf_cookie = request.cookies.get(settings.csrf_cookie_name)
        csrf_header = request.headers.get(settings.csrf_header_name)
        if (
            not csrf_cookie
            or not csrf_header
            or not secrets.compare_digest(csrf_cookie, csrf_header)
        ):
            raise AppError(
                "csrf_invalid", "Missing or invalid CSRF token", status.HTTP_403_FORBIDDEN
            )

    return user


def require_csrf_optional(
    request: Request,
    settings: Settings = Depends(get_settings),
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> None:
    """Placeholder dependency to surface X-CSRF-Token in OpenAPI."""
    _ = (request, settings, x_csrf_token)


def require_admin(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:
    if user.role != UserRole.ADMIN.value:
        from app.services.audit import record_audit

        record_audit(
            db,
            actor_id=user.id,
            actor_role=user.role,
            action="access.denied",
            entity_type="admin_route",
            entity_id=request.url.path,
            outcome="denied",
            request=request,
        )
        db.commit()
        raise AppError("forbidden", "Admin privileges required", status.HTTP_403_FORBIDDEN)
    return user

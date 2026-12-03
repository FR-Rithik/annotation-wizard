"""Authentication endpoints (SPEC.md §9.2 & §10.1)."""

from __future__ import annotations

import hashlib
import secrets
import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.contracts import UserRole
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.rate_limit import (
    RateLimit,
    account_limit_key,
    auth_rate_limiter,
    request_client_ip,
)
from app.core.security import (
    MIN_PASSWORD_LENGTH,
    create_session_token,
    generate_csrf_token,
    hash_password,
    verify_password,
)
from app.db.models import PasswordResetToken, User
from app.db.session import get_db
from app.services.audit import record_audit

router = APIRouter(prefix="/auth", tags=["auth"])
logger = get_logger(__name__)


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=128)
    display_name: str = Field(min_length=1, max_length=100)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class UserResponse(BaseModel):
    id: str
    email: str
    display_name: str
    role: str


class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=32, max_length=200)
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=128)


class PasswordResetResponse(BaseModel):
    message: str
    # Development-only mail sink; never written to application logs.
    development_token: str | None = None


def _check_auth_limit(
    request: Request,
    *,
    namespace: str,
    account: str,
    settings: Settings,
    include_account: bool = True,
) -> None:
    client_ip = request_client_ip(request)
    limits = [
        RateLimit(f"{namespace}:ip:{client_ip}", settings.auth_rate_limit_ip_attempts)
    ]
    if include_account:
        limits.append(
            RateLimit(
                account_limit_key(namespace, account),
                settings.auth_rate_limit_account_attempts,
            )
        )
    retry_after = auth_rate_limiter.check(limits, settings.auth_rate_limit_window_seconds)
    if retry_after is not None:
        raise AppError(
            "rate_limited",
            "Too many authentication attempts. Try again later.",
            status.HTTP_429_TOO_MANY_REQUESTS,
            {"retry_after_seconds": retry_after},
            headers={"Retry-After": str(retry_after)},
        )


def _set_auth_cookies(response: Response, user: User, settings: Settings) -> None:
    token = create_session_token(
        user_id=str(user.id),
        role=user.role,
        settings=settings,
        auth_version=user.auth_version,
    )
    csrf = generate_csrf_token()
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserResponse:
    _check_auth_limit(
        request,
        namespace="register",
        account=body.email,
        settings=settings,
    )
    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise AppError("invalid_email", "Please provide a valid email address")

    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise AppError(
            "email_taken", "An account with this email already exists", status.HTTP_409_CONFLICT
        )

    user = User(
        email=email,
        password_hash=hash_password(body.password),
        display_name=body.display_name.strip(),
        role=UserRole.USER.value,
        is_active=True,
        last_login_at=datetime.now(UTC),
    )
    db.add(user)
    db.flush()
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="auth.register",
        entity_type="user",
        entity_id=str(user.id),
        request=request,
    )
    db.commit()
    db.refresh(user)

    _set_auth_cookies(response, user, settings)
    return UserResponse(
        id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        role=user.role,
    )


@router.post("/login", response_model=UserResponse)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserResponse:
    email = body.email.strip().lower()
    _check_auth_limit(request, namespace="login", account=email, settings=settings)
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(body.password, user.password_hash):
        record_audit(
            db,
            actor_id=user.id if user else None,
            actor_role=user.role if user else None,
            action="auth.login_failed",
            entity_type="user",
            entity_id=str(user.id) if user else email,
            outcome="denied",
            request=request,
        )
        db.commit()
        raise AppError(
            "invalid_credentials", "Invalid email or password", status.HTTP_401_UNAUTHORIZED
        )
    if not user.is_active:
        record_audit(
            db,
            actor_id=user.id,
            actor_role=user.role,
            action="auth.login_failed",
            entity_type="user",
            entity_id=str(user.id),
            outcome="denied",
            request=request,
            details={"reason": "inactive"},
        )
        db.commit()
        raise AppError("account_disabled", "This account is deactivated", status.HTTP_403_FORBIDDEN)

    user.last_login_at = datetime.now(UTC)
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="auth.login",
        entity_type="user",
        entity_id=str(user.id),
        request=request,
    )
    db.commit()

    _set_auth_cookies(response, user, settings)
    return UserResponse(
        id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        role=user.role,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> None:
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="auth.logout",
        entity_type="user",
        entity_id=str(user.id),
        request=request,
    )
    db.commit()
    response.delete_cookie(settings.cookie_name, path="/")
    response.delete_cookie(settings.csrf_cookie_name, path="/")


@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse(
        id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        role=user.role,
    )


def _send_password_reset_email(email: str, token: str, settings: Settings) -> None:
    if not settings.smtp_host or not settings.smtp_from_email:
        return
    reset_url = f"{settings.public_base_url.rstrip('/')}#{urlencode({'reset_token': token})}"
    message = EmailMessage()
    message["Subject"] = "Reset your Annotation Wizard password"
    message["From"] = settings.smtp_from_email
    message["To"] = email
    message.set_content(
        "A password reset was requested for your account. "
        f"Open this link within {settings.password_reset_token_minutes} minutes:\n\n"
        f"{reset_url}\n\nIf you did not request this, you can ignore this message."
    )
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password or "")
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException):
        # Do not include exception text: SMTP diagnostics may contain recipient or token data.
        logger.warning("Password reset email delivery failed")


@router.post("/password-reset/request", response_model=PasswordResetResponse)
def request_password_reset(
    body: PasswordResetRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PasswordResetResponse:
    email = body.email.strip().lower()
    _check_auth_limit(request, namespace="password_reset", account=email, settings=settings)
    user = db.scalar(select(User).where(User.email == email, User.is_active.is_(True)))
    now = datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    response_token: str | None = None
    if user is not None:
        db.execute(
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        db.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
                created_at=now,
                expires_at=now + timedelta(minutes=settings.password_reset_token_minutes),
            )
        )
        db.commit()
        if settings.smtp_host and settings.smtp_from_email:
            _send_password_reset_email(email, token, settings)
        elif settings.environment.lower() not in {"production", "prod"}:
            response_token = token
    elif settings.environment.lower() not in {"production", "prod"}:
        # Return a throwaway token in development too, keeping known/unknown responses alike.
        response_token = token

    return PasswordResetResponse(
        message="If an active account matches that email, reset instructions have been sent.",
        development_token=response_token,
    )


@router.post("/password-reset/confirm")
def confirm_password_reset(
    body: PasswordResetConfirmRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    _check_auth_limit(
        request,
        namespace="password_reset_confirm",
        account=body.token,
        settings=settings,
        include_account=False,
    )
    token_hash = hashlib.sha256(body.token.encode("utf-8")).hexdigest()
    now = datetime.now(UTC)
    reset = db.scalar(
        select(PasswordResetToken)
        .where(
            PasswordResetToken.token_hash == token_hash,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > now,
        )
        .with_for_update()
    )
    if reset is None:
        raise AppError(
            "invalid_reset_token",
            "Reset token is invalid or expired",
            status.HTTP_400_BAD_REQUEST,
        )
    user = db.get(User, reset.user_id)
    if user is None or not user.is_active:
        raise AppError(
            "invalid_reset_token",
            "Reset token is invalid or expired",
            status.HTTP_400_BAD_REQUEST,
        )

    user.password_hash = hash_password(body.new_password)
    user.auth_version += 1
    reset.used_at = now
    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.id != reset.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="auth.password_reset",
        entity_type="user",
        entity_id=str(user.id),
        request=request,
    )
    db.commit()
    return {"message": "Password reset complete. Sign in with your new password."}

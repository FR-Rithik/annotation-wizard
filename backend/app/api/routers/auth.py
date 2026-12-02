"""Authentication endpoints (SPEC.md §9.2 & §10.1)."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.contracts import UserRole
from app.core.errors import AppError
from app.core.security import (
    MIN_PASSWORD_LENGTH,
    create_session_token,
    generate_csrf_token,
    hash_password,
    verify_password,
)
from app.db.models import User
from app.db.session import get_db
from app.services.audit import record_audit

router = APIRouter(prefix="/auth", tags=["auth"])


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


def _set_auth_cookies(response: Response, user: User, settings: Settings) -> None:
    token = create_session_token(user_id=str(user.id), role=user.role, settings=settings)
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

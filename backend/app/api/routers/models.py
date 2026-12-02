"""Model listing endpoints for authenticated users (MOD-06)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_user
from app.core.errors import AppError
from app.db.models import Model, User
from app.db.session import get_db

router = APIRouter(prefix="/models", tags=["models"])


class ModelVersionOut(BaseModel):
    id: str
    version: str
    label_map: dict[str, str]
    config: dict[str, Any]
    status: str


class ModelOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str
    task_type: str
    adapter_key: str
    versions: list[ModelVersionOut]


def _to_model_out(model: Model) -> ModelOut:
    active_versions = [v for v in model.versions if v.status == "active"]
    return ModelOut(
        id=str(model.id),
        slug=model.slug,
        name=model.name,
        description=model.description,
        task_type=model.task_type,
        adapter_key=model.adapter_key,
        versions=[
            ModelVersionOut(
                id=str(v.id),
                version=v.version,
                label_map=v.label_map,
                config=v.config,
                status=v.status,
            )
            for v in active_versions
        ],
    )


@router.get("", response_model=list[ModelOut])
def list_models(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ModelOut]:
    stmt = (
        select(Model)
        .where(Model.is_active.is_(True))
        .options(selectinload(Model.versions))
        .order_by(Model.created_at.asc())
    )
    models = db.scalars(stmt).all()
    return [_to_model_out(m) for m in models if any(v.status == "active" for v in m.versions)]


@router.get("/{model_id}", response_model=ModelOut)
def get_model(
    model_id: uuid.UUID,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ModelOut:
    stmt = (
        select(Model)
        .where(Model.id == model_id, Model.is_active.is_(True))
        .options(selectinload(Model.versions))
    )
    model = db.scalar(stmt)
    if model is None:
        raise AppError("not_found", "Model not found", status.HTTP_404_NOT_FOUND)
    return _to_model_out(model)

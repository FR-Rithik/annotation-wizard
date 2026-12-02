"""Admin endpoints for adapters, models, versions, users, runs, and stats (SPEC.md §9.2)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.adapters.base import AdapterError, TaskType
from app.adapters.default_registry import get_adapter_registry
from app.adapters.registry import AdapterNotFoundError
from app.api.deps import get_storage, require_admin
from app.api.routers.runs import AnnotationOut, RunItemOut, RunOut, _to_run_out
from app.core.contracts import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    CursorPage,
    ModelVersionStatus,
    UserRole,
)
from app.core.errors import AppError
from app.core.security import MIN_PASSWORD_LENGTH, hash_password
from app.db.models import AuditLog, Dataset, DatasetItem, Model, ModelVersion, Run, RunItem, User
from app.db.session import get_db
from app.services.audit import record_audit
from app.storage.local import LocalStorageBackend

router = APIRouter(prefix="/admin", tags=["admin"])


def _validate_config_against_schema(
    config: dict[str, Any], schema: dict[str, Any]
) -> dict[str, Any]:
    props: dict[str, dict[str, Any]] = schema.get("properties", {})
    if schema.get("additionalProperties") is False:
        unknown = set(config.keys()) - set(props.keys())
        if unknown:
            raise AppError(
                "invalid_config",
                f"Unknown config key(s): {', '.join(sorted(unknown))}",
            )

    resolved: dict[str, Any] = {}
    for key, spec in props.items():
        val = config.get(key, spec.get("default"))
        if val is None:
            continue
        expected_type = spec.get("type")
        if expected_type == "integer" and (isinstance(val, bool) or not isinstance(val, int)):
            raise AppError("invalid_config", f"Config '{key}' must be an integer")
        if expected_type == "number" and (
            isinstance(val, bool) or not isinstance(val, (int, float))
        ):
            raise AppError("invalid_config", f"Config '{key}' must be a number")
        if expected_type == "string" and not isinstance(val, str):
            raise AppError("invalid_config", f"Config '{key}' must be a string")
        if expected_type == "array" and not isinstance(val, list):
            raise AppError("invalid_config", f"Config '{key}' must be a list")
        if "enum" in spec and val not in spec["enum"]:
            raise AppError("invalid_config", f"Config '{key}' must be one of {spec['enum']}")
        if "minimum" in spec and isinstance(val, (int, float)) and val < spec["minimum"]:
            raise AppError("invalid_config", f"Config '{key}' must be >= {spec['minimum']}")
        if "maximum" in spec and isinstance(val, (int, float)) and val > spec["maximum"]:
            raise AppError("invalid_config", f"Config '{key}' must be <= {spec['maximum']}")
        resolved[key] = val
    return resolved


class AdapterInfoOut(BaseModel):
    adapter_key: str
    task_type: str
    data_type: str
    annotation_kind: str
    export_formats: list[str]
    config_schema: dict[str, Any]


class CreateModelRequest(BaseModel):
    slug: str = Field(min_length=2, max_length=100, pattern="^[a-z0-9-]+$")
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    task_type: TaskType
    adapter_key: str


class AdminModelVersionOut(BaseModel):
    id: str
    model_id: str
    version: str
    artifact_sha256: str
    label_map: dict[str, str]
    config: dict[str, Any]
    status: str
    created_at: datetime
    activated_at: datetime | None


class AdminModelOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str
    task_type: str
    adapter_key: str
    is_active: bool
    versions: list[AdminModelVersionOut]


class PatchModelVersionRequest(BaseModel):
    label_map: dict[str, str] | None = None
    config: dict[str, Any] | None = None


class AdminUserOut(BaseModel):
    id: str
    email: str
    display_name: str
    role: str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class AdminCreateUserRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=128)
    display_name: str = Field(min_length=1, max_length=100)
    role: UserRole = UserRole.USER


class AdminPatchUserRequest(BaseModel):
    role: UserRole | None = None
    is_active: bool | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=100)


def _to_mv_out(mv: ModelVersion) -> AdminModelVersionOut:
    return AdminModelVersionOut(
        id=str(mv.id),
        model_id=str(mv.model_id),
        version=mv.version,
        artifact_sha256=mv.artifact_sha256,
        label_map=mv.label_map,
        config=mv.config,
        status=mv.status,
        created_at=mv.created_at,
        activated_at=mv.activated_at,
    )


@router.get("/adapters", response_model=list[AdapterInfoOut])
def list_adapters(_admin: User = Depends(require_admin)) -> list[AdapterInfoOut]:
    registry = get_adapter_registry()
    return [
        AdapterInfoOut(
            adapter_key=a.adapter_key,
            task_type=a.task_type.value,
            data_type=a.data_type.value,
            annotation_kind=a.annotation_kind.value,
            export_formats=list(a.export_formats),
            config_schema=a.config_schema(),
        )
        for a in registry.list_adapters()
    ]


@router.get("/models", response_model=list[AdminModelOut])
def list_all_models(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[AdminModelOut]:
    models = list(
        db.scalars(
            select(Model).options(selectinload(Model.versions)).order_by(Model.created_at.desc())
        ).all()
    )
    return [
        AdminModelOut(
            id=str(m.id),
            slug=m.slug,
            name=m.name,
            description=m.description,
            task_type=m.task_type,
            adapter_key=m.adapter_key,
            is_active=m.is_active,
            versions=[_to_mv_out(v) for v in m.versions],
        )
        for m in models
    ]


@router.post("/models", response_model=AdminModelOut, status_code=status.HTTP_201_CREATED)
def create_model(
    body: CreateModelRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminModelOut:
    registry = get_adapter_registry()
    try:
        adapter = registry.get(body.adapter_key)
    except AdapterNotFoundError as exc:
        raise AppError("unknown_adapter", f"Unknown adapter_key: {body.adapter_key}") from exc

    if adapter.task_type != body.task_type:
        raise AppError(
            "task_type_mismatch",
            f"Adapter '{body.adapter_key}' supports '{adapter.task_type.value}', "
            f"not '{body.task_type.value}'",
        )

    if db.scalar(select(Model).where(Model.slug == body.slug)) is not None:
        raise AppError(
            "slug_taken", "A model with this slug already exists", status.HTTP_409_CONFLICT
        )

    model = Model(
        slug=body.slug,
        name=body.name.strip(),
        description=body.description.strip(),
        task_type=body.task_type.value,
        adapter_key=body.adapter_key,
        is_active=True,
        created_by=admin.id,
    )
    db.add(model)
    db.flush()
    record_audit(
        db,
        actor_id=admin.id,
        actor_role=admin.role,
        action="model.create",
        entity_type="model",
        entity_id=str(model.id),
        request=request,
        details={"slug": model.slug, "adapter_key": model.adapter_key},
    )
    db.commit()
    db.refresh(model)
    return AdminModelOut(
        id=str(model.id),
        slug=model.slug,
        name=model.name,
        description=model.description,
        task_type=model.task_type,
        adapter_key=model.adapter_key,
        is_active=model.is_active,
        versions=[],
    )


@router.post(
    "/models/{model_id}/versions",
    response_model=AdminModelVersionOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_model_version(
    model_id: uuid.UUID,
    request: Request,
    version: str = Form(min_length=1, max_length=64),
    label_map: str = Form(...),
    config: str = Form(default="{}"),
    file: UploadFile = File(...),
    tokenizer: UploadFile | None = File(default=None),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    storage: LocalStorageBackend = Depends(get_storage),
) -> AdminModelVersionOut:
    model = db.get(Model, model_id)
    if model is None:
        raise AppError("not_found", "Model not found", status.HTTP_404_NOT_FOUND)

    clean_version = version.strip()
    if (
        db.scalar(
            select(ModelVersion).where(
                ModelVersion.model_id == model.id, ModelVersion.version == clean_version
            )
        )
        is not None
    ):
        raise AppError("version_exists", "This version already exists", status.HTTP_409_CONFLICT)

    orig_name = Path(file.filename or "").name
    if Path(orig_name).suffix.lower() != ".onnx":
        raise AppError(
            "invalid_artifact_format",
            "Only .onnx model artifacts are accepted (pickle/PyTorch formats are forbidden)",
        )

    try:
        parsed_labels = json.loads(label_map)
        if not isinstance(parsed_labels, dict) or not parsed_labels:
            raise ValueError("label_map must be a non-empty JSON object")
        norm_label_map = {str(int(k)): str(v) for k, v in parsed_labels.items()}
    except Exception as exc:
        raise AppError("invalid_label_map", f"Invalid label_map JSON: {exc}") from exc

    try:
        parsed_config = json.loads(config)
        if not isinstance(parsed_config, dict):
            raise ValueError("config must be a JSON object")
    except Exception as exc:
        raise AppError("invalid_config", f"Invalid config JSON: {exc}") from exc

    adapter = get_adapter_registry().get(model.adapter_key)
    resolved_config = _validate_config_against_schema(parsed_config, adapter.config_schema())

    raw_bytes = await file.read()
    if not raw_bytes:
        raise AppError("empty_artifact", "Uploaded ONNX file is empty")

    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    prefix = f"models/{model.id}/{clean_version}"
    artifact_key = f"{prefix}/model.onnx"
    storage.put_bytes(artifact_key, raw_bytes)

    if tokenizer is not None:
        tok_bytes = await tokenizer.read()
        if tok_bytes:
            storage.put_bytes(f"{prefix}/tokenizer.json", tok_bytes)

    try:
        adapter.validate_artifact(
            storage.resolve_path(artifact_key),
            {int(k): v for k, v in norm_label_map.items()},
            resolved_config,
        )
    except AdapterError as exc:
        storage.delete_prefix(prefix)
        raise AppError("artifact_validation_failed", str(exc)) from exc

    mv = ModelVersion(
        model_id=model.id,
        version=clean_version,
        artifact_path=artifact_key,
        artifact_sha256=sha256,
        label_map=norm_label_map,
        config=resolved_config,
        status=ModelVersionStatus.DRAFT.value,
        created_by=admin.id,
    )
    db.add(mv)
    db.flush()
    record_audit(
        db,
        actor_id=admin.id,
        actor_role=admin.role,
        action="model_version.upload",
        entity_type="model_version",
        entity_id=str(mv.id),
        request=request,
        details={"model_id": str(model.id), "version": clean_version, "sha256": sha256},
    )
    db.commit()
    db.refresh(mv)
    return _to_mv_out(mv)


@router.patch("/model-versions/{version_id}", response_model=AdminModelVersionOut)
def patch_model_version(
    version_id: uuid.UUID,
    body: PatchModelVersionRequest,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminModelVersionOut:
    mv = db.get(ModelVersion, version_id)
    if mv is None:
        raise AppError("not_found", "Model version not found", status.HTTP_404_NOT_FOUND)

    used_by_run = db.scalar(select(Run.id).where(Run.model_version_id == mv.id).limit(1))
    if used_by_run is not None:
        raise AppError(
            "version_immutable",
            "Model version cannot be modified once a run has used it",
            status.HTTP_409_CONFLICT,
        )

    model = db.get(Model, mv.model_id)
    assert model is not None
    adapter = get_adapter_registry().get(model.adapter_key)

    if body.label_map is not None:
        mv.label_map = {str(int(k)): str(v) for k, v in body.label_map.items()}
    if body.config is not None:
        mv.config = _validate_config_against_schema(body.config, adapter.config_schema())

    db.commit()
    db.refresh(mv)
    return _to_mv_out(mv)


@router.post("/model-versions/{version_id}/activate", response_model=AdminModelVersionOut)
def activate_model_version(
    version_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    storage: LocalStorageBackend = Depends(get_storage),
) -> AdminModelVersionOut:
    mv = db.get(ModelVersion, version_id)
    if mv is None:
        raise AppError("not_found", "Model version not found", status.HTTP_404_NOT_FOUND)
    model = db.get(Model, mv.model_id)
    assert model is not None
    adapter = get_adapter_registry().get(model.adapter_key)

    try:
        session = adapter.load(
            storage.resolve_path(mv.artifact_path),
            {int(k): v for k, v in mv.label_map.items()},
            mv.config,
        )
        adapter.smoke_test(session)
    except AdapterError as exc:
        raise AppError("smoke_test_failed", f"Activation smoke test failed: {exc}") from exc

    mv.status = ModelVersionStatus.ACTIVE.value
    mv.activated_at = datetime.now(UTC)
    record_audit(
        db,
        actor_id=admin.id,
        actor_role=admin.role,
        action="model_version.activate",
        entity_type="model_version",
        entity_id=str(mv.id),
        request=request,
    )
    db.commit()
    db.refresh(mv)
    return _to_mv_out(mv)


@router.post("/model-versions/{version_id}/retire", response_model=AdminModelVersionOut)
def retire_model_version(
    version_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminModelVersionOut:
    mv = db.get(ModelVersion, version_id)
    if mv is None:
        raise AppError("not_found", "Model version not found", status.HTTP_404_NOT_FOUND)
    mv.status = ModelVersionStatus.RETIRED.value
    record_audit(
        db,
        actor_id=admin.id,
        actor_role=admin.role,
        action="model_version.retire",
        entity_type="model_version",
        entity_id=str(mv.id),
        request=request,
    )
    db.commit()
    db.refresh(mv)
    return _to_mv_out(mv)


@router.get("/users", response_model=list[AdminUserOut])
def list_users(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[AdminUserOut]:
    users = list(db.scalars(select(User).order_by(User.created_at.desc())).all())
    return [
        AdminUserOut(
            id=str(u.id),
            email=u.email,
            display_name=u.display_name,
            role=u.role,
            is_active=u.is_active,
            created_at=u.created_at,
            last_login_at=u.last_login_at,
        )
        for u in users
    ]


@router.post("/users", response_model=AdminUserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    body: AdminCreateUserRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminUserOut:
    email = body.email.strip().lower()
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise AppError("email_taken", "Email already exists", status.HTTP_409_CONFLICT)
    u = User(
        email=email,
        password_hash=hash_password(body.password),
        display_name=body.display_name.strip(),
        role=body.role.value,
        is_active=True,
    )
    db.add(u)
    db.flush()
    record_audit(
        db,
        actor_id=admin.id,
        actor_role=admin.role,
        action="user.create",
        entity_type="user",
        entity_id=str(u.id),
        request=request,
        details={"role": u.role},
    )
    db.commit()
    db.refresh(u)
    return AdminUserOut(
        id=str(u.id),
        email=u.email,
        display_name=u.display_name,
        role=u.role,
        is_active=u.is_active,
        created_at=u.created_at,
        last_login_at=u.last_login_at,
    )


@router.patch("/users/{user_id}", response_model=AdminUserOut)
def patch_user(
    user_id: uuid.UUID,
    body: AdminPatchUserRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminUserOut:
    u = db.get(User, user_id)
    if u is None:
        raise AppError("not_found", "User not found", status.HTTP_404_NOT_FOUND)
    if body.role is not None and body.role.value != u.role:
        u.role = body.role.value
        record_audit(
            db,
            actor_id=admin.id,
            actor_role=admin.role,
            action="user.role_change",
            entity_type="user",
            entity_id=str(u.id),
            request=request,
            details={"new_role": u.role},
        )
    if body.is_active is not None and body.is_active != u.is_active:
        u.is_active = body.is_active
        if not u.is_active:
            record_audit(
                db,
                actor_id=admin.id,
                actor_role=admin.role,
                action="user.deactivate",
                entity_type="user",
                entity_id=str(u.id),
                request=request,
            )
    if body.display_name is not None:
        u.display_name = body.display_name.strip()
    db.commit()
    db.refresh(u)
    return AdminUserOut(
        id=str(u.id),
        email=u.email,
        display_name=u.display_name,
        role=u.role,
        is_active=u.is_active,
        created_at=u.created_at,
        last_login_at=u.last_login_at,
    )


@router.get("/runs", response_model=CursorPage[RunOut])
def list_all_runs(
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: int = Query(default=0, ge=0),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CursorPage[RunOut]:
    rows = list(
        db.scalars(
            select(Run).order_by(Run.created_at.desc()).offset(cursor).limit(limit + 1)
        ).all()
    )
    has_more = len(rows) > limit
    out: list[RunOut] = []
    for r in rows[:limit]:
        mv = db.get(ModelVersion, r.model_version_id)
        assert mv is not None
        model = db.get(Model, mv.model_id)
        assert model is not None
        out.append(_to_run_out(r, mv, model))
    return CursorPage(
        items=out,
        next_cursor=str(cursor + limit) if has_more else None,
        has_more=has_more,
    )


@router.get("/runs/{run_id}/items", response_model=CursorPage[RunItemOut])
def admin_list_run_items(
    run_id: uuid.UUID,
    request: Request,
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: int = Query(default=0, ge=0),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CursorPage[RunItemOut]:
    run = db.get(Run, run_id)
    if run is None:
        raise AppError("not_found", "Run not found", status.HTTP_404_NOT_FOUND)
    if run.owner_id != admin.id:
        record_audit(
            db,
            actor_id=admin.id,
            actor_role=admin.role,
            action="admin.view_user_data",
            entity_type="run",
            entity_id=str(run.id),
            request=request,
            details={"target_owner_id": str(run.owner_id)},
        )
        db.commit()
    rows = list(
        db.scalars(
            select(RunItem)
            .join(DatasetItem, RunItem.dataset_item_id == DatasetItem.id)
            .where(RunItem.run_id == run.id)
            .options(selectinload(RunItem.dataset_item), selectinload(RunItem.annotations))
            .order_by(DatasetItem.ordinal.asc())
            .offset(cursor)
            .limit(limit + 1)
        ).all()
    )
    has_more = len(rows) > limit
    items_out = [
        RunItemOut(
            id=str(ri.id),
            dataset_item_id=str(ri.dataset_item_id),
            ordinal=ri.dataset_item.ordinal,
            status=ri.status,
            error_message=ri.error_message,
            inference_ms=ri.inference_ms,
            review_status=ri.review_status,
            metadata=ri.dataset_item.item_metadata,
            file_url=None,
            thumb_url=None,
            text_content=ri.dataset_item.text_content,
            annotations=[
                AnnotationOut(
                    id=str(ann.id),
                    kind=ann.kind,
                    original=ann.original,
                    current=ann.current,
                    status=ann.status,
                    confidence=float(ann.confidence) if ann.confidence is not None else None,
                    updated_at=ann.updated_at,
                )
                for ann in ri.annotations
            ],
        )
        for ri in rows[:limit]
    ]
    return CursorPage(
        items=items_out,
        next_cursor=str(cursor + limit) if has_more else None,
        has_more=has_more,
    )


@router.get("/stats")
def admin_stats(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    users_count = db.scalar(select(func.count()).select_from(User)) or 0
    models_count = db.scalar(select(func.count()).select_from(Model)) or 0
    datasets_count = db.scalar(select(func.count()).select_from(Dataset)) or 0
    storage_bytes = db.scalar(select(func.coalesce(func.sum(Dataset.size_bytes), 0))) or 0
    run_counts = dict(db.execute(select(Run.status, func.count()).group_by(Run.status)).all())
    return {
        "users_count": int(users_count),
        "models_count": int(models_count),
        "datasets_count": int(datasets_count),
        "storage_bytes": int(storage_bytes),
        "runs_by_status": {str(k): int(v) for k, v in run_counts.items()},
    }


class AuditLogOut(BaseModel):
    id: int
    occurred_at: datetime
    actor_id: str | None
    actor_role: str | None
    action: str
    entity_type: str
    entity_id: str
    outcome: str
    ip_address: str | None
    details: dict[str, Any]


@router.get("/audit-logs", response_model=CursorPage[AuditLogOut])
def list_audit_logs(
    actor_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    outcome: str | None = Query(default=None),
    from_dt: datetime | None = Query(default=None),
    to_dt: datetime | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: int = Query(default=0, ge=0),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CursorPage[AuditLogOut]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    if actor_id is not None:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if action is not None:
        stmt = stmt.where(AuditLog.action == action)
    if entity_type is not None:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id is not None:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if outcome is not None:
        stmt = stmt.where(AuditLog.outcome == outcome)
    if from_dt is not None:
        stmt = stmt.where(AuditLog.occurred_at >= from_dt)
    if to_dt is not None:
        stmt = stmt.where(AuditLog.occurred_at <= to_dt)

    rows = list(db.scalars(stmt.offset(cursor).limit(limit + 1)).all())
    has_more = len(rows) > limit
    return CursorPage(
        items=[
            AuditLogOut(
                id=a.id,
                occurred_at=a.occurred_at,
                actor_id=str(a.actor_id) if a.actor_id else None,
                actor_role=a.actor_role,
                action=a.action,
                entity_type=a.entity_type,
                entity_id=a.entity_id,
                outcome=a.outcome,
                ip_address=str(a.ip_address) if a.ip_address else None,
                details=a.details,
            )
            for a in rows[:limit]
        ],
        next_cursor=str(cursor + limit) if has_more else None,
        has_more=has_more,
    )

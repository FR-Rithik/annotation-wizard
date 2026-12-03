"""Export request, listing, status, and download endpoints (SPEC.md §8 & §9.2)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.default_registry import get_adapter_registry
from app.api.deps import get_current_user, get_storage
from app.api.routers.runs import _get_owned_run
from app.core.config import Settings, get_settings
from app.core.contracts import ExportStatus
from app.core.errors import AppError
from app.db.models import Export, Model, ModelVersion, Run, RunEvent, User
from app.db.session import get_db
from app.services.audit import record_audit
from app.storage.local import LocalStorageBackend

router = APIRouter(tags=["exports"])


class CreateExportRequest(BaseModel):
    format: str
    scope: str = "all"
    include_files: bool = False


class ExportOut(BaseModel):
    id: str
    run_id: str
    format: str
    scope: str
    include_files: bool
    status: str
    file_sha256: str | None
    size_bytes: int | None
    item_count: int | None
    error_message: str | None
    created_at: datetime
    expires_at: datetime | None


def _to_export_out(exp: Export) -> ExportOut:
    expires_at = exp.expires_at
    is_expired = (
        expires_at is not None
        and expires_at <= datetime.now(UTC)
        and exp.status in {ExportStatus.READY.value, ExportStatus.FAILED.value}
    )
    return ExportOut(
        id=str(exp.id),
        run_id=str(exp.run_id),
        format=exp.format,
        scope=exp.scope,
        include_files=exp.include_files,
        status=ExportStatus.EXPIRED.value if is_expired else exp.status,
        file_sha256=exp.file_sha256,
        size_bytes=exp.size_bytes,
        item_count=exp.item_count,
        error_message=exp.error_message,
        created_at=exp.created_at,
        expires_at=exp.expires_at,
    )


def _get_owned_export(db: Session, export_id: uuid.UUID, owner_id: uuid.UUID) -> Export:
    exp = db.get(Export, export_id)
    if exp is None:
        raise AppError("not_found", "Export not found", status.HTTP_404_NOT_FOUND)
    run = db.scalar(select(Run).where(Run.id == exp.run_id, Run.owner_id == owner_id))
    if run is None:
        raise AppError("not_found", "Export not found", status.HTTP_404_NOT_FOUND)
    return exp


@router.post(
    "/runs/{run_id}/exports", response_model=ExportOut, status_code=status.HTTP_202_ACCEPTED
)
def create_export(
    run_id: uuid.UUID,
    body: CreateExportRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ExportOut:
    run = _get_owned_run(db, run_id, user.id)
    mv = db.get(ModelVersion, run.model_version_id)
    assert mv is not None
    model = db.get(Model, mv.model_id)
    assert model is not None
    adapter = get_adapter_registry().get(model.adapter_key)

    if body.format not in adapter.export_formats:
        raise AppError(
            "invalid_export_format",
            f"Format '{body.format}' is not supported for {model.task_type}. "
            f"Allowed: {', '.join(adapter.export_formats)}",
        )
    if body.scope not in ("all", "reviewed_only"):
        raise AppError("invalid_scope", "Scope must be 'all' or 'reviewed_only'")

    now = datetime.now(UTC)
    exp = Export(
        run_id=run.id,
        requested_by=user.id,
        format=body.format,
        scope=body.scope,
        include_files=body.include_files if adapter.data_type == "image" else False,
        status=ExportStatus.QUEUED.value,
        created_at=now,
        expires_at=now + timedelta(days=settings.export_ttl_days),
    )
    db.add(exp)
    db.add(
        RunEvent(
            run_id=run.id,
            event_type="export_requested",
            message=f"Export requested ({body.format}, {body.scope}).",
            payload={"format": body.format, "scope": body.scope},
            created_at=now,
        )
    )
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="export.request",
        entity_type="export",
        entity_id=str(exp.id),
        request=request,
        details={"run_id": str(run.id), "format": body.format, "scope": body.scope},
    )
    db.commit()
    db.refresh(exp)
    return _to_export_out(exp)


@router.get("/runs/{run_id}/exports", response_model=list[ExportOut])
def list_run_exports(
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ExportOut]:
    run = _get_owned_run(db, run_id, user.id)
    rows = list(
        db.scalars(
            select(Export).where(Export.run_id == run.id).order_by(Export.created_at.desc())
        ).all()
    )
    return [_to_export_out(e) for e in rows]


@router.get("/exports/{export_id}", response_model=ExportOut)
def get_export(
    export_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExportOut:
    return _to_export_out(_get_owned_export(db, export_id, user.id))


@router.get("/exports/{export_id}/download")
def download_export(
    export_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: LocalStorageBackend = Depends(get_storage),
) -> FileResponse:
    exp = _get_owned_export(db, export_id, user.id)
    if exp.expires_at is not None and exp.expires_at <= datetime.now(UTC):
        if exp.file_path:
            storage.delete(exp.file_path)
        exp.file_path = None
        exp.status = ExportStatus.EXPIRED.value
        exp.completed_at = datetime.now(UTC)
        db.commit()
        raise AppError("export_expired", "Export has expired", status.HTTP_410_GONE)
    if exp.status != ExportStatus.READY.value or not exp.file_path:
        raise AppError(
            "export_not_ready", f"Export status is '{exp.status}'", status.HTTP_409_CONFLICT
        )
    path = storage.resolve_path(exp.file_path)
    if not path.is_file():
        raise AppError("not_found", "Export file missing", status.HTTP_404_NOT_FOUND)
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="export.download",
        entity_type="export",
        entity_id=str(exp.id),
        request=request,
    )
    db.commit()
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"export_{exp.format}_{exp.id}.zip",
    )

"""Dataset upload, listing, item preview, and deletion endpoints (SPEC.md §9.2)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import DataType
from app.api.deps import get_current_user, get_storage
from app.core.config import Settings, get_settings
from app.core.contracts import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    CursorPage,
    DatasetStatus,
)
from app.core.errors import AppError
from app.db.models import Dataset, DatasetItem, User
from app.db.session import get_db
from app.services.audit import record_audit
from app.storage.local import LocalStorageBackend

router = APIRouter(prefix="/datasets", tags=["datasets"])


class DatasetOut(BaseModel):
    id: str
    name: str
    data_type: str
    status: str
    source_filename: str
    item_count: int
    size_bytes: int
    text_column: str | None
    validation_report: dict[str, Any] | None
    created_at: datetime
    expires_at: datetime | None


class DatasetPatchRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    text_column: str | None = Field(default=None, min_length=1, max_length=200)
    extend_by_days: int | None = Field(default=None, ge=1, le=365)


class DatasetItemOut(BaseModel):
    id: str
    ordinal: int
    metadata: dict[str, Any]
    text_preview: str | None = None
    thumb_url: str | None = None
    file_url: str | None = None


def _to_dataset_out(ds: Dataset) -> DatasetOut:
    return DatasetOut(
        id=str(ds.id),
        name=ds.name,
        data_type=ds.data_type,
        status=ds.status,
        source_filename=ds.source_filename,
        item_count=ds.item_count,
        size_bytes=ds.size_bytes,
        text_column=ds.text_column,
        validation_report=ds.validation_report,
        created_at=ds.created_at,
        expires_at=ds.expires_at,
    )


def _get_owned_dataset(db: Session, dataset_id: uuid.UUID, owner_id: uuid.UUID) -> Dataset:
    ds = db.scalar(
        select(Dataset).where(
            Dataset.id == dataset_id,
            Dataset.owner_id == owner_id,
            Dataset.status != DatasetStatus.DELETED.value,
        )
    )
    if ds is None:
        raise AppError("not_found", "Dataset not found", status.HTTP_404_NOT_FOUND)
    return ds


@router.post("", response_model=DatasetOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_dataset(
    request: Request,
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
    data_type: DataType = Form(default=DataType.IMAGE),
    text_column: str | None = Form(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: LocalStorageBackend = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> DatasetOut:
    raw_name = Path(file.filename or "upload.zip").name
    dataset_name = (name or Path(raw_name).stem or "Untitled dataset").strip()[:200]
    ext = "zip" if data_type == DataType.IMAGE else "csv"

    ds_id = uuid.uuid4()
    source_key = f"datasets/{ds_id}/source/upload.{ext}"

    max_bytes = settings.max_upload_mb * 1024 * 1024
    total_read = 0
    chunks: list[bytes] = []
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > max_bytes:
            raise AppError(
                "upload_too_large",
                f"Upload exceeds {settings.max_upload_mb} MB limit",
                status.HTTP_413_CONTENT_TOO_LARGE,
            )
        chunks.append(chunk)

    if total_read == 0:
        raise AppError("empty_upload", "Uploaded file is empty")

    storage.put_bytes(source_key, b"".join(chunks))

    ttl = (
        timedelta(hours=settings.demo_ttl_hours)
        if user.role == "demo"
        else timedelta(days=settings.dataset_ttl_days)
    )
    ds = Dataset(
        id=ds_id,
        owner_id=user.id,
        name=dataset_name,
        data_type=data_type.value,
        status=DatasetStatus.VALIDATING.value,
        source_filename=raw_name,
        source_storage_key=source_key,
        text_column=text_column.strip() if text_column else None,
        item_count=0,
        size_bytes=total_read,
        expires_at=datetime.now(UTC) + ttl,
    )
    db.add(ds)
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="dataset.upload",
        entity_type="dataset",
        entity_id=str(ds.id),
        request=request,
        details={"data_type": ds.data_type, "size_bytes": total_read},
    )
    db.commit()
    db.refresh(ds)
    return _to_dataset_out(ds)


@router.get("", response_model=CursorPage[DatasetOut])
def list_datasets(
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CursorPage[DatasetOut]:
    stmt = (
        select(Dataset)
        .where(Dataset.owner_id == user.id, Dataset.status != DatasetStatus.DELETED.value)
        .order_by(Dataset.created_at.desc())
        .offset(cursor)
        .limit(limit + 1)
    )
    rows = list(db.scalars(stmt).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    return CursorPage(
        items=[_to_dataset_out(ds) for ds in page_rows],
        next_cursor=str(cursor + limit) if has_more else None,
        has_more=has_more,
    )


@router.get("/{dataset_id}", response_model=DatasetOut)
def get_dataset(
    dataset_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DatasetOut:
    return _to_dataset_out(_get_owned_dataset(db, dataset_id, user.id))


@router.patch("/{dataset_id}", response_model=DatasetOut)
def patch_dataset(
    dataset_id: uuid.UUID,
    body: DatasetPatchRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DatasetOut:
    ds = _get_owned_dataset(db, dataset_id, user.id)
    changed_fields: list[str] = []
    if body.name is not None:
        name = body.name.strip()
        if name != ds.name:
            ds.name = name
            changed_fields.append("name")
    if body.text_column is not None and ds.data_type == DataType.TEXT.value:
        new_col = body.text_column.strip()
        if new_col != ds.text_column:
            ds.text_column = new_col
            changed_fields.append("text_column")
            for item in list(ds.items):
                db.delete(item)
            ds.item_count = 0
            ds.status = DatasetStatus.VALIDATING.value
    if body.extend_by_days is not None:
        if user.role == "demo":
            raise AppError(
                "retention_extension_unavailable",
                "Demo data uses a fixed retention period",
                status.HTTP_403_FORBIDDEN,
            )
        now = datetime.now(UTC)
        expiry_base = max(ds.expires_at or now, now)
        ds.expires_at = expiry_base + timedelta(days=body.extend_by_days)
        changed_fields.append("expires_at")
    if changed_fields:
        record_audit(
            db,
            actor_id=user.id,
            actor_role=user.role,
            action="dataset.update",
            entity_type="dataset",
            entity_id=str(ds.id),
            request=request,
            details={"fields": changed_fields},
        )
    db.commit()
    db.refresh(ds)
    return _to_dataset_out(ds)


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_dataset(
    dataset_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: LocalStorageBackend = Depends(get_storage),
) -> None:
    ds = _get_owned_dataset(db, dataset_id, user.id)
    ds.status = DatasetStatus.DELETED.value
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="dataset.delete",
        entity_type="dataset",
        entity_id=str(ds.id),
        request=request,
    )
    db.delete(ds)
    db.commit()
    storage.delete_prefix(f"datasets/{dataset_id}")


@router.get("/{dataset_id}/items", response_model=CursorPage[DatasetItemOut])
def list_dataset_items(
    dataset_id: uuid.UUID,
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CursorPage[DatasetItemOut]:
    ds = _get_owned_dataset(db, dataset_id, user.id)
    stmt = (
        select(DatasetItem)
        .where(DatasetItem.dataset_id == ds.id)
        .order_by(DatasetItem.ordinal.asc())
        .offset(cursor)
        .limit(limit + 1)
    )
    rows = list(db.scalars(stmt).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items_out = [
        DatasetItemOut(
            id=str(item.id),
            ordinal=item.ordinal,
            metadata=item.item_metadata,
            text_preview=item.text_content[:200] if item.text_content else None,
            thumb_url=f"/api/v1/datasets/{ds.id}/items/{item.id}/thumb"
            if item.thumb_storage_key
            else None,
            file_url=f"/api/v1/datasets/{ds.id}/items/{item.id}/file" if item.storage_key else None,
        )
        for item in page_rows
    ]
    return CursorPage(
        items=items_out,
        next_cursor=str(cursor + limit) if has_more else None,
        has_more=has_more,
    )


@router.get("/{dataset_id}/items/{item_id}/file")
def get_dataset_item_file(
    dataset_id: uuid.UUID,
    item_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: LocalStorageBackend = Depends(get_storage),
) -> FileResponse:
    ds = _get_owned_dataset(db, dataset_id, user.id)
    item = db.scalar(
        select(DatasetItem).where(DatasetItem.id == item_id, DatasetItem.dataset_id == ds.id)
    )
    if item is None or not item.storage_key:
        raise AppError("not_found", "Dataset item not found", status.HTTP_404_NOT_FOUND)
    path = storage.resolve_path(item.storage_key)
    if not path.is_file():
        raise AppError("not_found", "Image file missing", status.HTTP_404_NOT_FOUND)
    return FileResponse(path)


@router.get("/{dataset_id}/items/{item_id}/thumb")
def get_dataset_item_thumb(
    dataset_id: uuid.UUID,
    item_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: LocalStorageBackend = Depends(get_storage),
) -> FileResponse:
    ds = _get_owned_dataset(db, dataset_id, user.id)
    item = db.scalar(
        select(DatasetItem).where(DatasetItem.id == item_id, DatasetItem.dataset_id == ds.id)
    )
    if item is None or not item.thumb_storage_key:
        raise AppError("not_found", "Thumbnail not found", status.HTTP_404_NOT_FOUND)
    path = storage.resolve_path(item.thumb_storage_key)
    if not path.is_file():
        raise AppError("not_found", "Thumbnail file missing", status.HTTP_404_NOT_FOUND)
    return FileResponse(path, media_type="image/webp")

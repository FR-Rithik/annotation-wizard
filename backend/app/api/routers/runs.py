"""Run creation, progress polling, and prediction item listing endpoints (SPEC.md §9.2)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.adapters.base import TaskType
from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.contracts import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    CursorPage,
    DatasetStatus,
    ModelVersionStatus,
    RunItemReviewStatus,
    RunItemStatus,
    RunReviewStatus,
    RunStatus,
)
from app.core.errors import AppError
from app.core.pagination import decode_id_cursor, encode_id_cursor
from app.db.models import (
    Dataset,
    DatasetItem,
    Model,
    ModelVersion,
    Run,
    RunEvent,
    RunItem,
    User,
)
from app.db.session import get_db
from app.services.audit import record_audit

router = APIRouter(prefix="/runs", tags=["runs"])

TASK_TO_DATA_TYPE = {
    TaskType.IMAGE_DETECTION.value: "image",
    TaskType.TEXT_CLASSIFICATION.value: "text",
}


class CreateRunRequest(BaseModel):
    dataset_id: uuid.UUID
    model_version_id: uuid.UUID
    params: dict[str, Any] = Field(default_factory=dict)


class RunModelSummary(BaseModel):
    model: str
    version: str
    task_type: str
    label_map: dict[str, str]


class RunOut(BaseModel):
    id: str
    dataset_id: str
    model_version_id: str
    status: str
    review_status: str
    params: dict[str, Any]
    items_total: int
    items_done: int
    items_failed: int
    error_summary: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    model_version: RunModelSummary


class AnnotationOut(BaseModel):
    id: str
    kind: str
    original: dict[str, Any] | None
    current: dict[str, Any] | None
    status: str
    confidence: float | None
    updated_at: datetime


class RunItemOut(BaseModel):
    id: str
    dataset_item_id: str
    ordinal: int
    status: str
    error_message: str | None
    inference_ms: int | None
    review_status: str
    metadata: dict[str, Any]
    file_url: str | None
    thumb_url: str | None
    text_content: str | None
    annotations: list[AnnotationOut]


def _to_run_out(run: Run, mv: ModelVersion, model: Model) -> RunOut:
    return RunOut(
        id=str(run.id),
        dataset_id=str(run.dataset_id),
        model_version_id=str(run.model_version_id),
        status=run.status,
        review_status=run.review_status,
        params=run.params,
        items_total=run.items_total,
        items_done=run.items_done,
        items_failed=run.items_failed,
        error_summary=run.error_summary,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        model_version=RunModelSummary(
            model=model.name,
            version=mv.version,
            task_type=model.task_type,
            label_map=mv.label_map,
        ),
    )


def _get_owned_run(db: Session, run_id: uuid.UUID, owner_id: uuid.UUID) -> Run:
    run = db.scalar(select(Run).where(Run.id == run_id, Run.owner_id == owner_id))
    if run is None:
        raise AppError("not_found", "Run not found", status.HTTP_404_NOT_FOUND)
    return run


@router.post("", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
def create_run(
    body: CreateRunRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RunOut:
    if user.role == "demo":
        active_count = len(
            db.scalars(
                select(Run.id).where(
                    Run.owner_id == user.id,
                    Run.status.in_([RunStatus.QUEUED.value, RunStatus.RUNNING.value]),
                )
            ).all()
        )
        if active_count >= settings.demo_max_active_runs:
            raise AppError(
                "demo_quota_exceeded",
                f"Demo accounts are limited to {settings.demo_max_active_runs} active run(s)",
                status.HTTP_429_TOO_MANY_REQUESTS,
            )
    if idempotency_key:
        existing = db.scalar(
            select(Run).where(Run.owner_id == user.id, Run.idempotency_key == idempotency_key)
        )
        if existing is not None:
            mv_ex = db.get(ModelVersion, existing.model_version_id)
            assert mv_ex is not None
            model_ex = db.get(Model, mv_ex.model_id)
            assert model_ex is not None
            return _to_run_out(existing, mv_ex, model_ex)

    ds = db.scalar(
        select(Dataset).where(
            Dataset.id == body.dataset_id,
            Dataset.owner_id == user.id,
            Dataset.status != DatasetStatus.DELETED.value,
        )
    )
    if ds is None:
        raise AppError("not_found", "Dataset not found", status.HTTP_404_NOT_FOUND)
    if ds.status != DatasetStatus.READY.value:
        raise AppError("dataset_not_ready", f"Dataset status is '{ds.status}', expected 'ready'")

    mv = db.get(ModelVersion, body.model_version_id)
    if mv is None or mv.status != ModelVersionStatus.ACTIVE.value:
        raise AppError("not_found", "Active model version not found", status.HTTP_404_NOT_FOUND)

    model = db.get(Model, mv.model_id)
    if model is None or not model.is_active:
        raise AppError("not_found", "Active model not found", status.HTTP_404_NOT_FOUND)

    expected_data_type = TASK_TO_DATA_TYPE.get(model.task_type)
    if expected_data_type != ds.data_type:
        raise AppError(
            "incompatible_types",
            f"Dataset type '{ds.data_type}' is incompatible with model task '{model.task_type}'",
        )

    dataset_items = list(
        db.scalars(
            select(DatasetItem)
            .where(DatasetItem.dataset_id == ds.id)
            .order_by(DatasetItem.ordinal.asc())
        ).all()
    )
    if not dataset_items:
        raise AppError("empty_dataset", "Dataset contains no items")

    now = datetime.now(UTC)
    run = Run(
        owner_id=user.id,
        dataset_id=ds.id,
        model_version_id=mv.id,
        status=RunStatus.QUEUED.value,
        review_status=RunReviewStatus.NOT_STARTED.value,
        params=body.params,
        idempotency_key=idempotency_key,
        items_total=len(dataset_items),
        items_done=0,
        items_failed=0,
        created_at=now,
        queued_at=now,
    )
    db.add(run)
    db.flush()

    for item in dataset_items:
        db.add(
            RunItem(
                run_id=run.id,
                dataset_item_id=item.id,
                status=RunItemStatus.PENDING.value,
                review_status=RunItemReviewStatus.PENDING.value,
            )
        )

    db.add(
        RunEvent(
            run_id=run.id,
            event_type="queued",
            message=f"Run queued with {len(dataset_items)} item(s).",
            payload={"items_total": len(dataset_items)},
            created_at=now,
        )
    )
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="run.create",
        entity_type="run",
        entity_id=str(run.id),
        request=request,
        details={"dataset_id": str(ds.id), "model_version_id": str(mv.id)},
    )
    db.commit()
    db.refresh(run)
    return _to_run_out(run, mv, model)


@router.get("", response_model=CursorPage[RunOut])
def list_runs(
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CursorPage[RunOut]:
    stmt = (
        select(Run)
        .where(Run.owner_id == user.id)
        .order_by(Run.created_at.desc())
        .offset(cursor)
        .limit(limit + 1)
    )
    rows = list(db.scalars(stmt).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    out: list[RunOut] = []
    for r in page_rows:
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


@router.get("/{run_id}", response_model=RunOut)
def get_run(
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RunOut:
    run = _get_owned_run(db, run_id, user.id)
    mv = db.get(ModelVersion, run.model_version_id)
    assert mv is not None
    model = db.get(Model, mv.model_id)
    assert model is not None
    return _to_run_out(run, mv, model)


@router.get("/{run_id}/items", response_model=CursorPage[RunItemOut])
def list_run_items(
    run_id: uuid.UUID,
    review_status: str | None = Query(default=None),
    label: str | None = Query(default=None),
    min_confidence: float | None = Query(default=None, ge=0.0, le=1.0),
    edited: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    sort: str = Query(default="ordinal", pattern="^(ordinal|confidence)$"),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CursorPage[RunItemOut]:
    run = _get_owned_run(db, run_id, user.id)
    stmt = (
        select(RunItem)
        .join(DatasetItem, RunItem.dataset_item_id == DatasetItem.id)
        .where(RunItem.run_id == run.id)
        .options(selectinload(RunItem.dataset_item), selectinload(RunItem.annotations))
        .order_by(DatasetItem.ordinal.asc())
    )
    all_rows = list(db.scalars(stmt).all())

    search_lower = search.strip().lower() if search else None
    filtered: list[RunItem] = []
    for ri in all_rows:
        if review_status and ri.review_status != review_status:
            continue
        if search_lower and search_lower not in (ri.dataset_item.text_content or "").lower():
            continue
        active_anns = [a for a in ri.annotations if a.status != "deleted"]
        if label and not any((a.current or {}).get("label") == label for a in active_anns):
            continue
        if min_confidence is not None and not any(
            a.confidence is not None and float(a.confidence) >= min_confidence for a in active_anns
        ):
            continue
        if edited is not None:
            has_edits = any(a.status in ("edited", "added", "deleted") for a in ri.annotations)
            if has_edits != edited:
                continue
        filtered.append(ri)

    if sort == "confidence":

        def _min_conf(ri: RunItem) -> float:
            confs = [
                float(a.confidence)
                for a in ri.annotations
                if a.status != "deleted" and a.confidence is not None
            ]
            return min(confs) if confs else 1.0

        filtered.sort(key=_min_conf)

    page_rows = filtered[cursor : cursor + limit]
    has_more = len(filtered) > cursor + limit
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
            file_url=(
                f"/api/v1/datasets/{run.dataset_id}/items/{ri.dataset_item_id}/file"
                if ri.dataset_item.storage_key
                else None
            ),
            thumb_url=(
                f"/api/v1/datasets/{run.dataset_id}/items/{ri.dataset_item_id}/thumb"
                if ri.dataset_item.thumb_storage_key
                else None
            ),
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
                if ann.status != "deleted"
            ],
        )
        for ri in page_rows
    ]
    return CursorPage(
        items=items_out,
        next_cursor=str(cursor + limit) if has_more else None,
        has_more=has_more,
    )


@router.get("/{run_id}/items/{item_id}", response_model=RunItemOut)
def get_run_item(
    run_id: uuid.UUID,
    item_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RunItemOut:
    run = _get_owned_run(db, run_id, user.id)
    ri = db.scalar(
        select(RunItem)
        .where(RunItem.run_id == run.id, RunItem.id == item_id)
        .options(selectinload(RunItem.dataset_item), selectinload(RunItem.annotations))
    )
    if ri is None:
        raise AppError("not_found", "Run item not found", status.HTTP_404_NOT_FOUND)
    return RunItemOut(
        id=str(ri.id),
        dataset_item_id=str(ri.dataset_item_id),
        ordinal=ri.dataset_item.ordinal,
        status=ri.status,
        error_message=ri.error_message,
        inference_ms=ri.inference_ms,
        review_status=ri.review_status,
        metadata=ri.dataset_item.item_metadata,
        file_url=(
            f"/api/v1/datasets/{run.dataset_id}/items/{ri.dataset_item_id}/file"
            if ri.dataset_item.storage_key
            else None
        ),
        thumb_url=(
            f"/api/v1/datasets/{run.dataset_id}/items/{ri.dataset_item_id}/thumb"
            if ri.dataset_item.thumb_storage_key
            else None
        ),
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


class RunEventOut(BaseModel):
    id: int
    event_type: str
    message: str
    payload: dict[str, Any]
    created_at: datetime


@router.get("/{run_id}/events", response_model=CursorPage[RunEventOut])
def list_run_events(
    run_id: uuid.UUID,
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CursorPage[RunEventOut]:
    run = _get_owned_run(db, run_id, user.id)
    cursor_id = decode_id_cursor(cursor)
    stmt = select(RunEvent).where(RunEvent.run_id == run.id)
    if cursor_id is not None:
        stmt = stmt.where(RunEvent.id < cursor_id)
    rows = list(db.scalars(stmt.order_by(RunEvent.id.desc()).limit(limit + 1)).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    return CursorPage(
        items=[
            RunEventOut(
                id=ev.id,
                event_type=ev.event_type,
                message=ev.message,
                payload=ev.payload,
                created_at=ev.created_at,
            )
            for ev in page_rows
        ],
        next_cursor=encode_id_cursor(page_rows[-1].id) if has_more else None,
        has_more=has_more,
    )


@router.post("/{run_id}/cancel", response_model=RunOut)
def cancel_run(
    run_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RunOut:
    run = _get_owned_run(db, run_id, user.id)
    if run.status not in (RunStatus.QUEUED.value, RunStatus.RUNNING.value):
        raise AppError(
            "cannot_cancel",
            f"Run in status '{run.status}' cannot be cancelled",
            status.HTTP_409_CONFLICT,
        )
    now = datetime.now(UTC)
    run.status = RunStatus.CANCELLED.value
    run.finished_at = now
    db.add(
        RunEvent(
            run_id=run.id,
            event_type="cancelled",
            message="Run cancelled by user.",
            payload={},
            created_at=now,
        )
    )
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="run.cancel",
        entity_type="run",
        entity_id=str(run.id),
        request=request,
    )
    db.commit()
    db.refresh(run)
    mv = db.get(ModelVersion, run.model_version_id)
    assert mv is not None
    model = db.get(Model, mv.model_id)
    assert model is not None
    return _to_run_out(run, mv, model)


@router.post("/{run_id}/retry-failed", response_model=RunOut)
def retry_failed_items(
    run_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RunOut:
    run = _get_owned_run(db, run_id, user.id)
    if run.status != RunStatus.COMPLETED_WITH_ERRORS.value:
        raise AppError(
            "cannot_retry",
            f"Only 'completed_with_errors' runs can be retried (got '{run.status}')",
            status.HTTP_409_CONFLICT,
        )
    failed_items = list(
        db.scalars(
            select(RunItem).where(
                RunItem.run_id == run.id, RunItem.status == RunItemStatus.FAILED.value
            )
        ).all()
    )
    for ri in failed_items:
        ri.status = RunItemStatus.PENDING.value
        ri.error_message = None

    now = datetime.now(UTC)
    run.status = RunStatus.QUEUED.value
    run.items_done = max(0, run.items_done - len(failed_items))
    run.items_failed = 0
    run.error_summary = None
    run.claimed_by = None
    run.finished_at = None
    run.queued_at = now
    db.add(
        RunEvent(
            run_id=run.id,
            event_type="retried",
            message=f"Requeued {len(failed_items)} failed item(s).",
            payload={"retried_count": len(failed_items)},
            created_at=now,
        )
    )
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="run.retry",
        entity_type="run",
        entity_id=str(run.id),
        request=request,
        details={"retried_count": len(failed_items)},
    )
    db.commit()
    db.refresh(run)
    mv = db.get(ModelVersion, run.model_version_id)
    assert mv is not None
    model = db.get(Model, mv.model_id)
    assert model is not None
    return _to_run_out(run, mv, model)

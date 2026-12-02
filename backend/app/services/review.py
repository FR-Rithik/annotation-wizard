"""Annotation review lifecycle and conflict-safe editing service (SPEC.md §7)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.contracts import (
    AnnotationStatus,
    BBoxPayload,
    LabelPayload,
    RunItemReviewStatus,
    RunItemStatus,
    RunReviewStatus,
    strip_model_scores,
)
from app.core.errors import AppError
from app.db.models import Annotation, ModelVersion, Run, RunEvent, RunItem


def _validate_payload(
    kind: str, payload: dict[str, Any], label_map: dict[str, str]
) -> dict[str, Any]:
    cleaned = strip_model_scores(payload)
    try:
        if kind == "bbox":
            parsed = BBoxPayload.model_validate(cleaned)
            out = parsed.model_dump(exclude={"score"})
        elif kind == "label":
            parsed_l = LabelPayload.model_validate(cleaned)
            out = parsed_l.model_dump(exclude={"score", "scores"})
        else:
            raise AppError("invalid_kind", f"Unsupported annotation kind: {kind}")
    except ValidationError as exc:
        raise AppError(
            "invalid_annotation",
            "Invalid annotation payload",
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            {"errors": exc.errors()},
        ) from exc

    expected_label = label_map.get(str(out["label_id"]))
    if expected_label is None:
        raise AppError("invalid_label", f"Unknown label_id {out['label_id']}")
    out["label"] = expected_label
    return out


def _touch_review_in_progress(run: Run, run_item: RunItem) -> None:
    run_item.review_status = RunItemReviewStatus.PENDING.value
    run_item.reviewed_by = None
    run_item.reviewed_at = None
    if run.review_status != RunReviewStatus.IN_PROGRESS.value:
        run.review_status = RunReviewStatus.IN_PROGRESS.value


def get_owned_run_item(
    db: Session,
    run_id: uuid.UUID,
    item_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> tuple[Run, RunItem]:
    run = db.scalar(select(Run).where(Run.id == run_id, Run.owner_id == owner_id))
    if run is None:
        raise AppError("not_found", "Run not found", status.HTTP_404_NOT_FOUND)
    ri = db.scalar(select(RunItem).where(RunItem.id == item_id, RunItem.run_id == run.id))
    if ri is None:
        raise AppError("not_found", "Run item not found", status.HTTP_404_NOT_FOUND)
    return run, ri


def get_owned_annotation(
    db: Session,
    annotation_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> tuple[Run, RunItem, Annotation]:
    ann = db.get(Annotation, annotation_id)
    if ann is None:
        raise AppError("not_found", "Annotation not found", status.HTTP_404_NOT_FOUND)
    ri = db.get(RunItem, ann.run_item_id)
    if ri is None:
        raise AppError("not_found", "Annotation not found", status.HTTP_404_NOT_FOUND)
    run = db.scalar(select(Run).where(Run.id == ri.run_id, Run.owner_id == owner_id))
    if run is None:
        raise AppError("not_found", "Annotation not found", status.HTTP_404_NOT_FOUND)
    return run, ri, ann


def add_annotation(
    db: Session,
    *,
    run: Run,
    run_item: RunItem,
    user_id: uuid.UUID,
    kind: str,
    payload: dict[str, Any],
) -> Annotation:
    mv = db.get(ModelVersion, run.model_version_id)
    assert mv is not None
    cleaned = _validate_payload(kind, payload, mv.label_map)
    now = datetime.now(UTC)
    ann = Annotation(
        run_item_id=run_item.id,
        kind=kind,
        original=None,
        current=cleaned,
        status=AnnotationStatus.ADDED.value,
        confidence=None,
        schema_version=1,
        updated_by=user_id,
        updated_at=now,
    )
    db.add(ann)
    _touch_review_in_progress(run, run_item)
    db.commit()
    db.refresh(ann)
    return ann


def edit_annotation(
    db: Session,
    *,
    run: Run,
    run_item: RunItem,
    ann: Annotation,
    user_id: uuid.UUID,
    expected_updated_at: datetime,
    new_current: dict[str, Any],
) -> Annotation:
    if ann.status == AnnotationStatus.DELETED.value:
        raise AppError(
            "annotation_deleted", "Cannot edit a deleted annotation", status.HTTP_409_CONFLICT
        )

    if abs((ann.updated_at - expected_updated_at).total_seconds()) > 1e-3:
        raise AppError(
            "edit_conflict",
            "Annotation was modified elsewhere; reload and retry",
            status.HTTP_409_CONFLICT,
        )

    mv = db.get(ModelVersion, run.model_version_id)
    assert mv is not None
    cleaned = _validate_payload(ann.kind, new_current, mv.label_map)

    if ann.original is not None:
        orig_clean = strip_model_scores(ann.original)
        ann.status = (
            AnnotationStatus.UNCHANGED.value
            if cleaned == orig_clean
            else AnnotationStatus.EDITED.value
        )
    else:
        ann.status = AnnotationStatus.ADDED.value

    ann.current = cleaned
    ann.updated_by = user_id
    ann.updated_at = datetime.now(UTC)
    _touch_review_in_progress(run, run_item)
    db.commit()
    db.refresh(ann)
    return ann


def delete_annotation(
    db: Session,
    *,
    run: Run,
    run_item: RunItem,
    ann: Annotation,
    user_id: uuid.UUID,
) -> None:
    if ann.kind == "label":
        raise AppError(
            "cannot_delete_label",
            "Single-label text annotations cannot be deleted; edit the label instead",
        )
    if ann.status == AnnotationStatus.ADDED.value or ann.original is None:
        db.delete(ann)
    else:
        ann.current = None
        ann.status = AnnotationStatus.DELETED.value
        ann.updated_by = user_id
        ann.updated_at = datetime.now(UTC)
    _touch_review_in_progress(run, run_item)
    db.commit()


def reset_annotation(
    db: Session,
    *,
    run: Run,
    run_item: RunItem,
    ann: Annotation,
    user_id: uuid.UUID,
) -> Annotation:
    if ann.status == AnnotationStatus.ADDED.value or ann.original is None:
        raise AppError("cannot_reset_added", "User-added annotations cannot be reset to original")
    ann.current = dict(ann.original)
    ann.status = AnnotationStatus.UNCHANGED.value
    ann.updated_by = user_id
    ann.updated_at = datetime.now(UTC)
    _touch_review_in_progress(run, run_item)
    db.commit()
    db.refresh(ann)
    return ann


def reset_run_item(
    db: Session,
    *,
    run: Run,
    run_item: RunItem,
    user_id: uuid.UUID,
) -> None:
    now = datetime.now(UTC)
    annotations = list(
        db.scalars(select(Annotation).where(Annotation.run_item_id == run_item.id)).all()
    )
    for ann in annotations:
        if ann.status == AnnotationStatus.ADDED.value or ann.original is None:
            db.delete(ann)
        else:
            ann.current = dict(ann.original)
            ann.status = AnnotationStatus.UNCHANGED.value
            ann.updated_by = user_id
            ann.updated_at = now
    _touch_review_in_progress(run, run_item)
    db.commit()


def set_item_review_status(
    db: Session,
    *,
    run: Run,
    run_item: RunItem,
    user_id: uuid.UUID,
    target_status: RunItemReviewStatus,
) -> RunItem:
    if target_status == RunItemReviewStatus.REVIEWED:
        if run_item.status != RunItemStatus.SUCCEEDED.value:
            raise AppError("item_not_succeeded", "Only succeeded items can be marked reviewed")
        run_item.review_status = RunItemReviewStatus.REVIEWED.value
        run_item.reviewed_by = user_id
        run_item.reviewed_at = datetime.now(UTC)
        if run.review_status == RunReviewStatus.NOT_STARTED.value:
            run.review_status = RunReviewStatus.IN_PROGRESS.value
    else:
        run_item.review_status = RunItemReviewStatus.PENDING.value
        run_item.reviewed_by = None
        run_item.reviewed_at = None
        if run.review_status == RunReviewStatus.REVIEWED.value:
            run.review_status = RunReviewStatus.IN_PROGRESS.value
    db.commit()
    db.refresh(run_item)
    return run_item


def mark_run_reviewed(db: Session, *, run: Run) -> Run:
    unreviewed = db.scalar(
        select(RunItem.id)
        .where(
            RunItem.run_id == run.id,
            RunItem.status == RunItemStatus.SUCCEEDED.value,
            RunItem.review_status != RunItemReviewStatus.REVIEWED.value,
        )
        .limit(1)
    )
    if unreviewed is not None:
        raise AppError(
            "unreviewed_items_remain",
            "All succeeded items must be marked reviewed before marking the run reviewed",
        )
    run.review_status = RunReviewStatus.REVIEWED.value
    db.add(
        RunEvent(
            run_id=run.id,
            event_type="reviewed",
            message="Run marked as reviewed.",
            payload={},
            created_at=datetime.now(UTC),
        )
    )
    db.commit()
    db.refresh(run)
    return run


def bulk_accept_items(
    db: Session,
    *,
    run: Run,
    user_id: uuid.UUID,
    min_confidence: float,
) -> int:
    """Mark all succeeded items whose active annotations meet min_confidence as reviewed."""
    from sqlalchemy.orm import selectinload

    items = list(
        db.scalars(
            select(RunItem)
            .where(
                RunItem.run_id == run.id,
                RunItem.status == RunItemStatus.SUCCEEDED.value,
                RunItem.review_status == RunItemReviewStatus.PENDING.value,
            )
            .options(selectinload(RunItem.annotations))
        ).all()
    )
    now = datetime.now(UTC)
    accepted = 0
    for ri in items:
        active = [a for a in ri.annotations if a.status != AnnotationStatus.DELETED.value]
        if not active:
            continue
        if all(a.confidence is not None and float(a.confidence) >= min_confidence for a in active):
            ri.review_status = RunItemReviewStatus.REVIEWED.value
            ri.reviewed_by = user_id
            ri.reviewed_at = now
            accepted += 1

    if accepted > 0 and run.review_status == RunReviewStatus.NOT_STARTED.value:
        run.review_status = RunReviewStatus.IN_PROGRESS.value
    db.commit()
    return accepted

"""Annotation review endpoints (SPEC.md §9.2)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import AnnotationKind
from app.api.deps import get_current_user
from app.api.routers.runs import AnnotationOut, RunOut, _get_owned_run, _to_run_out
from app.core.contracts import RunItemReviewStatus
from app.db.models import Model, ModelVersion, RunItem, User
from app.db.session import get_db
from app.services import review as review_svc
from app.services.audit import record_audit, record_review_saved_summary

router = APIRouter(tags=["review"])


class AddAnnotationRequest(BaseModel):
    kind: AnnotationKind = AnnotationKind.BBOX
    current: dict[str, Any]


class PatchAnnotationRequest(BaseModel):
    expected_updated_at: datetime
    current: dict[str, Any]


class ItemReviewRequest(BaseModel):
    review_status: RunItemReviewStatus


class BulkAcceptRequest(BaseModel):
    min_confidence: float = 0.6


def _to_ann_out(ann: Any) -> AnnotationOut:
    return AnnotationOut(
        id=str(ann.id),
        kind=ann.kind,
        original=ann.original,
        current=ann.current,
        status=ann.status,
        confidence=float(ann.confidence) if ann.confidence is not None else None,
        updated_at=ann.updated_at,
    )


@router.post(
    "/runs/{run_id}/items/{item_id}/annotations",
    response_model=AnnotationOut,
    status_code=status.HTTP_201_CREATED,
)
def add_annotation(
    run_id: uuid.UUID,
    item_id: uuid.UUID,
    body: AddAnnotationRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnnotationOut:
    run, ri = review_svc.get_owned_run_item(db, run_id, item_id, user.id)
    ann = review_svc.add_annotation(
        db,
        run=run,
        run_item=ri,
        user_id=user.id,
        kind=body.kind.value,
        payload=body.current,
    )
    if record_review_saved_summary(
        db, run=run, user_id=user.id, actor_role=user.role, request=request
    ):
        db.commit()
    return _to_ann_out(ann)


@router.patch("/annotations/{annotation_id}", response_model=AnnotationOut)
def patch_annotation(
    annotation_id: uuid.UUID,
    body: PatchAnnotationRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnnotationOut:
    run, ri, ann = review_svc.get_owned_annotation(db, annotation_id, user.id)
    updated = review_svc.edit_annotation(
        db,
        run=run,
        run_item=ri,
        ann=ann,
        user_id=user.id,
        expected_updated_at=body.expected_updated_at,
        new_current=body.current,
    )
    if record_review_saved_summary(
        db, run=run, user_id=user.id, actor_role=user.role, request=request
    ):
        db.commit()
    return _to_ann_out(updated)


@router.delete("/annotations/{annotation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_annotation(
    annotation_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    run, ri, ann = review_svc.get_owned_annotation(db, annotation_id, user.id)
    review_svc.delete_annotation(db, run=run, run_item=ri, ann=ann, user_id=user.id)
    if record_review_saved_summary(
        db, run=run, user_id=user.id, actor_role=user.role, request=request
    ):
        db.commit()


@router.post("/annotations/{annotation_id}/reset", response_model=AnnotationOut)
def reset_annotation(
    annotation_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnnotationOut:
    run, ri, ann = review_svc.get_owned_annotation(db, annotation_id, user.id)
    restored = review_svc.reset_annotation(db, run=run, run_item=ri, ann=ann, user_id=user.id)
    if record_review_saved_summary(
        db, run=run, user_id=user.id, actor_role=user.role, request=request
    ):
        db.commit()
    return _to_ann_out(restored)


@router.post("/runs/{run_id}/items/{item_id}/reset", status_code=status.HTTP_204_NO_CONTENT)
def reset_item(
    run_id: uuid.UUID,
    item_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    run, ri = review_svc.get_owned_run_item(db, run_id, item_id, user.id)
    review_svc.reset_run_item(db, run=run, run_item=ri, user_id=user.id)
    if record_review_saved_summary(
        db, run=run, user_id=user.id, actor_role=user.role, request=request
    ):
        db.commit()


@router.post("/runs/{run_id}/items/{item_id}/review")
def review_item(
    run_id: uuid.UUID,
    item_id: uuid.UUID,
    body: ItemReviewRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    run, ri = review_svc.get_owned_run_item(db, run_id, item_id, user.id)
    updated = review_svc.set_item_review_status(
        db,
        run=run,
        run_item=ri,
        user_id=user.id,
        target_status=body.review_status,
    )
    return {"id": str(updated.id), "review_status": updated.review_status}


@router.post("/runs/{run_id}/bulk-accept")
def bulk_accept(
    run_id: uuid.UUID,
    body: BulkAcceptRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    run = _get_owned_run(db, run_id, user.id)
    count = review_svc.bulk_accept_items(
        db, run=run, user_id=user.id, min_confidence=body.min_confidence
    )
    return {"accepted_count": count}


@router.post("/runs/{run_id}/mark-reviewed", response_model=RunOut)
def mark_run_reviewed(
    run_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RunOut:
    run = _get_owned_run(db, run_id, user.id)
    updated = review_svc.mark_run_reviewed(db, run=run)
    record_audit(
        db,
        actor_id=user.id,
        actor_role=user.role,
        action="run.reviewed",
        entity_type="run",
        entity_id=str(updated.id),
        request=request,
    )
    db.commit()
    mv = db.scalar(select(ModelVersion).where(ModelVersion.id == updated.model_version_id))
    assert mv is not None
    model = db.scalar(select(Model).where(Model.id == mv.model_id))
    assert model is not None
    return _to_run_out(updated, mv, model)


@router.get("/runs/{run_id}/stats")
def run_review_stats(
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Review quality signals over reviewed items (SPEC.md §7.5)."""
    from sqlalchemy.orm import selectinload

    run = _get_owned_run(db, run_id, user.id)
    reviewed_items = list(
        db.scalars(
            select(RunItem)
            .where(RunItem.run_id == run.id, RunItem.review_status == "reviewed")
            .options(selectinload(RunItem.annotations))
        ).all()
    )
    unchanged = 0
    edited = 0
    deleted = 0
    added = 0
    label_changed = 0
    label_total = 0

    for ri in reviewed_items:
        for ann in ri.annotations:
            if ann.status == "unchanged":
                unchanged += 1
            elif ann.status == "edited":
                edited += 1
            elif ann.status == "deleted":
                deleted += 1
            elif ann.status == "added":
                added += 1
            if ann.kind == "label" and ann.status != "deleted":
                label_total += 1
                if ann.status == "edited":
                    label_changed += 1

    model_total = unchanged + edited + deleted
    reviewed_count = len(reviewed_items)
    return {
        "reviewed_items": reviewed_count,
        "acceptance_rate": round(unchanged / model_total, 4) if model_total else None,
        "edit_rate": round(edited / model_total, 4) if model_total else None,
        "deletion_rate": round(deleted / model_total, 4) if model_total else None,
        "additions_per_item": round(added / reviewed_count, 4) if reviewed_count else None,
        "label_change_rate": round(label_changed / label_total, 4) if label_total else None,
    }

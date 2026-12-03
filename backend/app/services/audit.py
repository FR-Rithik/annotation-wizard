"""Audit logging and summarized review activity service (SPEC.md §11.1 & §11.2)."""

from __future__ import annotations

import ipaddress
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Annotation, AuditLog, Run, RunEvent, RunItem

REVIEW_SUMMARY_WINDOW_SECONDS = 300


def record_audit(
    db: Session,
    *,
    actor_id: uuid.UUID | None,
    actor_role: str | None,
    action: str,
    entity_type: str,
    entity_id: str,
    outcome: str = "success",
    request: Request | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    ip_addr: str | None = None
    user_agent: str | None = None
    if request is not None:
        if request.client and request.client.host:
            try:
                ip_addr = str(ipaddress.ip_address(request.client.host))
            except ValueError:
                ip_addr = None
        ua = request.headers.get("User-Agent")
        if ua:
            user_agent = ua[:300]

    db.add(
        AuditLog(
            occurred_at=datetime.now(UTC),
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            outcome=outcome,
            ip_address=ip_addr,
            user_agent=user_agent,
            details=details or {},
        )
    )


def record_review_saved_summary(
    db: Session,
    *,
    run: Run,
    user_id: uuid.UUID,
    actor_role: str,
    request: Request | None = None,
) -> bool:
    """Emit at most one review_saved run event and review.saved audit event per 5-min window."""
    db.execute(select(Run.id).where(Run.id == run.id).with_for_update())
    cutoff = datetime.now(UTC) - timedelta(seconds=REVIEW_SUMMARY_WINDOW_SECONDS)
    recent = db.scalar(
        select(RunEvent.id)
        .where(
            RunEvent.run_id == run.id,
            RunEvent.event_type == "review_saved",
            RunEvent.created_at >= cutoff,
        )
        .limit(1)
    )
    if recent is not None:
        return False

    counts_rows = db.execute(
        select(Annotation.status, func.count())
        .join(RunItem, Annotation.run_item_id == RunItem.id)
        .where(RunItem.run_id == run.id, Annotation.status.in_(["edited", "added", "deleted"]))
        .group_by(Annotation.status)
    ).all()
    counts = {str(k): int(v) for k, v in counts_rows}
    edited = counts.get("edited", 0)
    added = counts.get("added", 0)
    deleted = counts.get("deleted", 0)
    summary_payload = {"edited": edited, "added": added, "deleted": deleted}

    db.add(
        RunEvent(
            run_id=run.id,
            event_type="review_saved",
            message=f"Review saved ({edited} edited, {added} added, {deleted} deleted).",
            payload=summary_payload,
            created_at=datetime.now(UTC),
        )
    )
    record_audit(
        db,
        actor_id=user_id,
        actor_role=actor_role,
        action="review.saved",
        entity_type="run",
        entity_id=str(run.id),
        outcome="success",
        request=request,
        details=summary_payload,
    )
    return True

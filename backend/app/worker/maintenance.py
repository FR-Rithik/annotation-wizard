"""Periodic expiry and purge jobs owned by the worker process."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import delete, or_, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.contracts import DatasetStatus, ExportStatus
from app.db.models import Dataset, Export, PasswordResetToken, Run, User
from app.services.audit import record_audit
from app.storage.base import StorageBackend


def purge_expired_data(
    session_factory: sessionmaker[Session],
    storage: StorageBackend,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> int:
    """Expire exports, remove expired datasets, and discard stale reset tokens.

    Rows are locked in bounded batches so this can share the worker database with run
    processing. File deletion is idempotent and always goes through StorageBackend.
    """
    current_time = now or datetime.now(UTC)
    demo_cutoff = current_time - timedelta(hours=settings.demo_ttl_hours)
    processed = 0
    with session_factory() as db:
        export_rows = list(
            db.scalars(
                select(Export)
                .join(Run, Export.run_id == Run.id)
                .join(User, Run.owner_id == User.id)
                .where(
                    Export.status.notin_([ExportStatus.EXPIRED.value, ExportStatus.RUNNING.value]),
                    or_(
                        Export.expires_at <= current_time,
                        (User.role == "demo") & (Export.created_at <= demo_cutoff),
                    ),
                )
                .order_by(Export.expires_at.asc().nullsfirst())
                .with_for_update(of=Export, skip_locked=True)
                .limit(settings.retention_batch_size)
            ).all()
        )
        for export in export_rows:
            if export.file_path:
                storage.delete(export.file_path)
            export.file_path = None
            export.status = ExportStatus.EXPIRED.value
            export.completed_at = current_time
            processed += 1

        dataset_rows = list(
            db.scalars(
                select(Dataset)
                .join(User, Dataset.owner_id == User.id)
                .where(
                    or_(
                        Dataset.status == DatasetStatus.DELETED.value,
                        Dataset.expires_at <= current_time,
                        (User.role == "demo") & (Dataset.created_at <= demo_cutoff),
                    )
                )
                .order_by(Dataset.expires_at.asc().nullsfirst())
                .with_for_update(of=Dataset, skip_locked=True)
                .limit(settings.retention_batch_size)
            ).all()
        )
        for dataset in dataset_rows:
            if dataset.status != DatasetStatus.DELETED.value:
                record_audit(
                    db,
                    actor_id=None,
                    actor_role=None,
                    action="dataset.expire",
                    entity_type="dataset",
                    entity_id=str(dataset.id),
                    details={"reason": "retention_policy"},
                )
            storage.delete_prefix(f"datasets/{dataset.id}")
            db.delete(dataset)
            processed += 1

        stale_tokens = db.execute(
            delete(PasswordResetToken).where(
                or_(
                    PasswordResetToken.expires_at <= current_time,
                    PasswordResetToken.used_at.is_not(None),
                )
            )
        )
        processed += int(cast(CursorResult[Any], stale_tokens).rowcount or 0)
        db.commit()
    return processed

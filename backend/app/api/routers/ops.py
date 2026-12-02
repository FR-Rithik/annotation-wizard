"""Health and readiness endpoints (SPEC.md §11.4)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_storage
from app.core.errors import AppError
from app.db.session import get_db
from app.storage.local import LocalStorageBackend

router = APIRouter(tags=["ops"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready(
    db: Session = Depends(get_db),
    storage: LocalStorageBackend = Depends(get_storage),
) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise AppError(
            "db_unavailable", "Database check failed", status.HTTP_503_SERVICE_UNAVAILABLE
        ) from exc

    if not storage.root.is_dir():
        raise AppError(
            "storage_unavailable", "Storage directory missing", status.HTTP_503_SERVICE_UNAVAILABLE
        )
    return {"status": "ready"}

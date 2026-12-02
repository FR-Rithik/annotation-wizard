"""Canonical annotation schemas, state machines, and API envelope contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

# ---------------------------------------------------------------------------
# Roles & lifecycle enums
# ---------------------------------------------------------------------------


class UserRole(StrEnum):
    ADMIN = "admin"
    USER = "user"
    DEMO = "demo"


class ModelVersionStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    RETIRED = "retired"


class DatasetStatus(StrEnum):
    UPLOADING = "uploading"
    VALIDATING = "validating"
    READY = "ready"
    INVALID = "invalid"
    DELETED = "deleted"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    COMPLETED_WITH_ERRORS = "completed_with_errors"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RunReviewStatus(StrEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    REVIEWED = "reviewed"


class RunItemStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RunItemReviewStatus(StrEnum):
    PENDING = "pending"
    REVIEWED = "reviewed"


class AnnotationStatus(StrEnum):
    UNCHANGED = "unchanged"
    EDITED = "edited"
    ADDED = "added"
    DELETED = "deleted"


class ExportStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"
    EXPIRED = "expired"


# ---------------------------------------------------------------------------
# Run state machine (SPEC.md §6.2 & diagrams.md §3)
# ---------------------------------------------------------------------------

ALLOWED_RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.QUEUED: frozenset({RunStatus.RUNNING, RunStatus.CANCELLED}),
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.COMPLETED,
            RunStatus.COMPLETED_WITH_ERRORS,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.QUEUED,  # stall recovery / graceful shutdown requeue
        }
    ),
    RunStatus.COMPLETED_WITH_ERRORS: frozenset({RunStatus.QUEUED}),  # retry failed items
    RunStatus.COMPLETED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
}


def validate_run_transition(current: RunStatus, target: RunStatus) -> None:
    """Raise ValueError if transitioning a run from current to target is illegal."""
    allowed = ALLOWED_RUN_TRANSITIONS[current]
    if target not in allowed:
        raise ValueError(f"Invalid run transition: {current.value} -> {target.value}")


# ---------------------------------------------------------------------------
# Canonical annotation JSON shapes (SPEC.md §4.5, §7.1)
# ---------------------------------------------------------------------------


class BBoxGeometry(BaseModel):
    """Axis-aligned box in original image pixels (origin top-left)."""

    model_config = ConfigDict(extra="forbid")

    x_min: float = Field(ge=0)
    y_min: float = Field(ge=0)
    x_max: float = Field(gt=0)
    y_max: float = Field(gt=0)

    @model_validator(mode="after")
    def check_ordering(self) -> BBoxGeometry:
        if self.x_max <= self.x_min or self.y_max <= self.y_min:
            raise ValueError("Box coordinates must satisfy x_max > x_min and y_max > y_min")
        return self


class BBoxPayload(BaseModel):
    """Canonical payload for kind='bbox'."""

    model_config = ConfigDict(extra="forbid")

    label_id: int = Field(ge=0)
    label: str = Field(min_length=1)
    box: BBoxGeometry
    score: float | None = Field(default=None, ge=0.0, le=1.0)


class LabelPayload(BaseModel):
    """Canonical payload for kind='label'."""

    model_config = ConfigDict(extra="forbid")

    label_id: int = Field(ge=0)
    label: str = Field(min_length=1)
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    scores: dict[str, float] | None = None


def strip_model_scores(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of an annotation payload without model-only score/scores fields.

    Used when storing user-edited or user-added `current` values (SPEC.md §4.5).
    """
    return {k: v for k, v in payload.items() if k not in ("score", "scores")}


# ---------------------------------------------------------------------------
# API envelope & pagination contracts (SPEC.md §9.1)
# ---------------------------------------------------------------------------

API_PREFIX = "/api/v1"
DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 200


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


T = TypeVar("T")


class CursorPage(BaseModel, Generic[T]):
    """Standard cursor-paginated list response."""

    items: list[T]
    next_cursor: str | None = None
    has_more: bool = False

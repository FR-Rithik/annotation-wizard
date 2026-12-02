"""Adapter interface and domain transfer objects (SPEC.md Section 5.2)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, BinaryIO, Protocol, runtime_checkable


class TaskType(StrEnum):
    """Supported model task types in v1."""

    IMAGE_DETECTION = "image_detection"
    TEXT_CLASSIFICATION = "text_classification"


class DataType(StrEnum):
    """Supported dataset media types in v1."""

    IMAGE = "image"
    TEXT = "text"


class AnnotationKind(StrEnum):
    """Canonical annotation payload kinds in v1."""

    BBOX = "bbox"
    LABEL = "label"


class ItemError(Exception):
    """Raised when a single item fails validation, pre-processing, or inference.

    The worker records the error on the run_item and continues processing the run.
    """


class AdapterError(Exception):
    """Raised when a model-level or run-level failure makes the whole run meaningless.

    Examples: corrupt ONNX artifact, incompatible label_map, invalid model output shape.
    The worker fails the entire run.
    """


@dataclass(slots=True)
class ModelSession:
    """Loaded model state created once per run by Adapter.load()."""

    onnx_session: Any
    label_map: dict[int, str]
    config: dict[str, Any]
    tokenizer: Any = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ValidationIssue:
    """One rejected file/row or warning produced during upload validation."""

    item_ref: str
    reason: str
    severity: str = "error"  # "error" | "warning"


@dataclass(slots=True)
class ValidationReport:
    """Result of Adapter.validate_upload()."""

    is_valid: bool
    accepted_count: int
    rejected_count: int
    issues: list[ValidationIssue] = field(default_factory=list)
    detected_columns: list[str] = field(default_factory=list)
    detected_delimiter: str | None = None
    summary: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class NewItem:
    """Item yielded by Adapter.ingest() for persistence by the core."""

    ordinal: int
    data_type: DataType
    source_name: str
    sha256: str
    content_bytes: bytes | None = None
    content_ext: str | None = None
    thumbnail_bytes: bytes | None = None
    text_content: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Item:
    """Item passed to Adapter.preprocess() and Adapter.postprocess()."""

    id: str
    ordinal: int
    data_type: DataType
    file_path: Path | None = None
    text_content: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AnnotationCandidate:
    """Canonical annotation emitted by Adapter.postprocess().

    Core persists this with original = payload, current = payload, status = unchanged.
    """

    kind: AnnotationKind
    payload: dict[str, Any]
    confidence: float | None = None
    schema_version: int = 1


@dataclass(slots=True)
class ExportAnnotationRecord:
    """Final annotation state passed to Adapter.export()."""

    kind: AnnotationKind
    original: dict[str, Any] | None
    current: dict[str, Any] | None
    status: str
    confidence: float | None


@dataclass(slots=True)
class ItemWithAnnotations:
    """Run item and its non-deleted/full annotations passed to Adapter.export()."""

    ordinal: int
    source_name: str
    review_status: str
    file_path: Path | None = None
    text_content: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    annotations: list[ExportAnnotationRecord] = field(default_factory=list)


@dataclass(slots=True)
class ExportRunContext:
    """Minimal run metadata passed to Adapter.export()."""

    run_id: str
    dataset_name: str
    model_name: str
    model_version: str
    artifact_sha256: str
    label_map: dict[int, str]
    scope: str
    include_files: bool = False


@dataclass(slots=True)
class ExportResult:
    """Result returned by Adapter.export()."""

    files_written: list[Path]
    item_count: int


@runtime_checkable
class Adapter(Protocol):
    """Contract every model adapter must implement (SPEC.md Section 5.2).

    Rules:
    - Adapters never access the database or the network.
    - Adapters read only the paths/streams they are given.
    - Raise ItemError for a single bad item; raise AdapterError for run-wide failures.
    """

    adapter_key: str
    task_type: TaskType
    data_type: DataType
    annotation_kind: AnnotationKind
    export_formats: tuple[str, ...]

    # Admin side: registering & validating a model version
    def config_schema(self) -> dict[str, Any]: ...

    def validate_artifact(
        self,
        path: Path,
        label_map: dict[int, str],
        config: dict[str, Any],
    ) -> None: ...

    def smoke_test(self, session: ModelSession) -> None: ...

    # Stages 1 and 2: upload validation and input ingestion
    def validate_upload(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
    ) -> ValidationReport: ...

    def ingest(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
    ) -> Iterable[NewItem]: ...

    # Stages 3 and 4: execution and output processing
    def load(
        self,
        artifact_path: Path,
        label_map: dict[int, str],
        config: dict[str, Any],
    ) -> ModelSession: ...

    def preprocess(self, item: Item, session: ModelSession) -> Any: ...

    def infer(self, batch: Any, session: ModelSession) -> Any: ...

    def postprocess(
        self,
        raw: Any,
        item: Item,
        session: ModelSession,
        params: dict[str, Any],
    ) -> list[AnnotationCandidate]: ...

    # Stage 5: export
    def export(
        self,
        fmt: str,
        run: ExportRunContext,
        items: Iterable[ItemWithAnnotations],
        out_dir: Path,
    ) -> ExportResult: ...

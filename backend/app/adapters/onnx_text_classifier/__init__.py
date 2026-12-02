"""ONNX text classification adapter stub (Phase 0 contract; full impl in Phase 3)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any, BinaryIO

from app.adapters.base import (
    AnnotationCandidate,
    AnnotationKind,
    DataType,
    ExportResult,
    ExportRunContext,
    Item,
    ItemWithAnnotations,
    ModelSession,
    NewItem,
    TaskType,
    ValidationReport,
)


class OnnxTextClassifierAdapter:
    """Contract stub for single-label ONNX text classification."""

    adapter_key: str = "onnx_text_classifier"
    task_type: TaskType = TaskType.TEXT_CLASSIFICATION
    data_type: DataType = DataType.TEXT
    annotation_kind: AnnotationKind = AnnotationKind.LABEL
    export_formats: tuple[str, ...] = ("csv", "json")

    def config_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "max_length": {"type": "integer", "default": 256, "minimum": 8, "maximum": 4096},
                "input_names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["input"],
                },
                "low_confidence_threshold": {
                    "type": "number",
                    "default": 0.6,
                    "minimum": 0.0,
                    "maximum": 1.0,
                },
                "top_k": {"type": "integer", "default": 1, "minimum": 1, "maximum": 1},
            },
            "additionalProperties": False,
        }

    def validate_artifact(
        self,
        path: Path,
        label_map: dict[int, str],
        config: dict[str, Any],
    ) -> None:
        raise NotImplementedError("Implemented in Phase 3/4")

    def smoke_test(self, session: ModelSession) -> None:
        raise NotImplementedError("Implemented in Phase 4")

    def validate_upload(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
    ) -> ValidationReport:
        raise NotImplementedError("Implemented in Phase 3")

    def ingest(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
    ) -> Iterable[NewItem]:
        raise NotImplementedError("Implemented in Phase 3")

    def load(
        self,
        artifact_path: Path,
        label_map: dict[int, str],
        config: dict[str, Any],
    ) -> ModelSession:
        raise NotImplementedError("Implemented in Phase 3")

    def preprocess(self, item: Item, session: ModelSession) -> Any:
        raise NotImplementedError("Implemented in Phase 3")

    def infer(self, batch: Any, session: ModelSession) -> Any:
        raise NotImplementedError("Implemented in Phase 3")

    def postprocess(
        self,
        raw: Any,
        item: Item,
        session: ModelSession,
        params: dict[str, Any],
    ) -> list[AnnotationCandidate]:
        raise NotImplementedError("Implemented in Phase 3")

    def export(
        self,
        fmt: str,
        run: ExportRunContext,
        items: Iterable[ItemWithAnnotations],
        out_dir: Path,
    ) -> ExportResult:
        raise NotImplementedError("Implemented in Phase 3")

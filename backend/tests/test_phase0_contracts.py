"""Phase 0 contract tests: adapter protocol, registry, annotation schemas, state machine."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.adapters import Adapter, AdapterRegistry, AnnotationKind, DataType, TaskType
from app.adapters.onnx_text_classifier import OnnxTextClassifierAdapter
from app.adapters.registry import AdapterNotFoundError
from app.adapters.yolo_detection import YoloDetectionAdapter
from app.core.contracts import (
    BBoxPayload,
    LabelPayload,
    RunStatus,
    strip_model_scores,
    validate_run_transition,
)
from app.storage.base import StorageError, validate_storage_key


def test_both_adapters_fit_protocol_and_register() -> None:
    registry = AdapterRegistry()
    yolo = YoloDetectionAdapter()
    text = OnnxTextClassifierAdapter()

    assert isinstance(yolo, Adapter)
    assert isinstance(text, Adapter)

    registry.register(yolo)
    registry.register(text)

    assert registry.get("yolo_detection").task_type == TaskType.IMAGE_DETECTION
    assert registry.get("yolo_detection").data_type == DataType.IMAGE
    assert registry.get("yolo_detection").annotation_kind == AnnotationKind.BBOX
    assert "yolo" in registry.get("yolo_detection").export_formats

    assert registry.get("onnx_text_classifier").task_type == TaskType.TEXT_CLASSIFICATION
    assert registry.get("onnx_text_classifier").data_type == DataType.TEXT
    assert registry.get("onnx_text_classifier").annotation_kind == AnnotationKind.LABEL
    assert "csv" in registry.get("onnx_text_classifier").export_formats

    assert "properties" in yolo.config_schema()
    assert "properties" in text.config_schema()

    with pytest.raises(AdapterNotFoundError):
        registry.get("nonexistent")


def test_canonical_bbox_and_label_payloads() -> None:
    bbox = BBoxPayload.model_validate(
        {
            "label_id": 2,
            "label": "D20",
            "box": {"x_min": 112.4, "y_min": 240.0, "x_max": 388.9, "y_max": 401.3},
            "score": 0.83,
        }
    )
    assert bbox.label == "D20"
    assert strip_model_scores(bbox.model_dump()) == {
        "label_id": 2,
        "label": "D20",
        "box": {"x_min": 112.4, "y_min": 240.0, "x_max": 388.9, "y_max": 401.3},
    }

    with pytest.raises(ValidationError):
        BBoxPayload.model_validate(
            {
                "label_id": 0,
                "label": "D00",
                "box": {"x_min": 100.0, "y_min": 100.0, "x_max": 50.0, "y_max": 200.0},
            }
        )

    label = LabelPayload.model_validate(
        {
            "label_id": 1,
            "label": "positive",
            "score": 0.91,
            "scores": {"negative": 0.07, "positive": 0.91, "neutral": 0.02},
        }
    )
    assert strip_model_scores(label.model_dump()) == {"label_id": 1, "label": "positive"}


def test_run_state_machine_transitions() -> None:
    validate_run_transition(RunStatus.QUEUED, RunStatus.RUNNING)
    validate_run_transition(RunStatus.QUEUED, RunStatus.CANCELLED)
    validate_run_transition(RunStatus.RUNNING, RunStatus.COMPLETED)
    validate_run_transition(RunStatus.RUNNING, RunStatus.COMPLETED_WITH_ERRORS)
    validate_run_transition(RunStatus.RUNNING, RunStatus.FAILED)
    validate_run_transition(RunStatus.RUNNING, RunStatus.QUEUED)
    validate_run_transition(RunStatus.COMPLETED_WITH_ERRORS, RunStatus.QUEUED)

    with pytest.raises(ValueError):
        validate_run_transition(RunStatus.COMPLETED, RunStatus.RUNNING)
    with pytest.raises(ValueError):
        validate_run_transition(RunStatus.FAILED, RunStatus.QUEUED)
    with pytest.raises(ValueError):
        validate_run_transition(RunStatus.CANCELLED, RunStatus.QUEUED)


def test_storage_key_validation() -> None:
    assert validate_storage_key("datasets/123/items/0.jpg") == "datasets/123/items/0.jpg"
    for bad in ("", "/etc/passwd", "../secret", "a\\b", "datasets/../other"):
        with pytest.raises(StorageError):
            validate_storage_key(bad)

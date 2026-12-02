"""Default AdapterRegistry populated with built-in v1 adapters."""

from __future__ import annotations

from functools import lru_cache

from app.adapters.onnx_text_classifier import OnnxTextClassifierAdapter
from app.adapters.registry import AdapterRegistry
from app.adapters.yolo_detection import YoloDetectionAdapter


@lru_cache
def get_adapter_registry() -> AdapterRegistry:
    registry = AdapterRegistry()
    registry.register(YoloDetectionAdapter())
    registry.register(OnnxTextClassifierAdapter())
    return registry

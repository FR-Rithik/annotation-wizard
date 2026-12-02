"""Model adapter contracts and registry."""

from app.adapters.base import (
    Adapter,
    AdapterError,
    AnnotationCandidate,
    AnnotationKind,
    DataType,
    ExportResult,
    Item,
    ItemError,
    ItemWithAnnotations,
    ModelSession,
    NewItem,
    TaskType,
    ValidationIssue,
    ValidationReport,
)
from app.adapters.registry import AdapterRegistry

__all__ = [
    "Adapter",
    "AdapterError",
    "AdapterRegistry",
    "AnnotationCandidate",
    "AnnotationKind",
    "DataType",
    "ExportResult",
    "Item",
    "ItemError",
    "ItemWithAnnotations",
    "ModelSession",
    "NewItem",
    "TaskType",
    "ValidationIssue",
    "ValidationReport",
]

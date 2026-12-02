"""StorageBackend contract (SPEC.md Section 4.6 & Decision D6)."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import BinaryIO, Protocol, runtime_checkable


class StorageError(Exception):
    """Raised on invalid storage keys or storage I/O failures."""


def validate_storage_key(key: str) -> str:
    """Validate that a storage key is a safe relative POSIX path without traversal."""
    if not key or key.startswith("/") or "\\" in key:
        raise StorageError(f"Invalid storage key: {key!r}")
    parts = PurePosixPath(key).parts
    if any(part in ("", ".", "..") for part in parts):
        raise StorageError(f"Path traversal is not allowed in storage key: {key!r}")
    return key


@runtime_checkable
class StorageBackend(Protocol):
    """Abstract interface for dataset, model artifact, and export file storage."""

    def put_bytes(self, key: str, data: bytes) -> str: ...

    def put_stream(self, key: str, stream: BinaryIO) -> str: ...

    def open_read(self, key: str) -> BinaryIO: ...

    def resolve_path(self, key: str) -> Path:
        """Return a readable local Path (for adapters/ONNX Runtime)."""
        ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def delete_prefix(self, prefix: str) -> int: ...

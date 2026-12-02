"""Local filesystem StorageBackend implementation (SPEC.md §4.6)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import BinaryIO

from app.storage.base import StorageError, validate_storage_key


class LocalStorageBackend:
    """Stores files under a single root directory using validated relative keys."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve_path(self, key: str) -> Path:
        clean = validate_storage_key(key)
        target = (self.root / clean).resolve()
        try:
            target.relative_to(self.root)
        except ValueError as exc:
            raise StorageError(f"Resolved path escapes storage root: {key!r}") from exc
        return target

    def put_bytes(self, key: str, data: bytes) -> str:
        target = self.resolve_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        return key

    def put_stream(self, key: str, stream: BinaryIO) -> str:
        target = self.resolve_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        with tmp.open("wb") as out:
            shutil.copyfileobj(stream, out, length=1024 * 1024)
        tmp.replace(target)
        return key

    def open_read(self, key: str) -> BinaryIO:
        target = self.resolve_path(key)
        if not target.is_file():
            raise StorageError(f"Missing file for key: {key!r}")
        return target.open("rb")

    def exists(self, key: str) -> bool:
        return self.resolve_path(key).is_file()

    def delete(self, key: str) -> None:
        target = self.resolve_path(key)
        if target.is_file():
            target.unlink()

    def delete_prefix(self, prefix: str) -> int:
        target = self.resolve_path(prefix)
        if not target.exists():
            return 0
        count = 0
        if target.is_dir():
            for child in target.rglob("*"):
                if child.is_file():
                    count += 1
            shutil.rmtree(target)
        elif target.is_file():
            target.unlink()
            count = 1
        return count

"""In-code registry mapping adapter_key to Adapter instances."""

from __future__ import annotations

from app.adapters.base import Adapter


class AdapterNotFoundError(KeyError):
    """Raised when an adapter_key is not registered."""


class AdapterRegistry:
    """Registry of model adapters resolved by adapter_key."""

    def __init__(self) -> None:
        self._adapters: dict[str, Adapter] = {}

    def register(self, adapter: Adapter) -> None:
        """Register an adapter instance under its adapter_key."""
        key = adapter.adapter_key
        if not key:
            raise ValueError("Adapter must define a non-empty adapter_key")
        if key in self._adapters:
            raise ValueError(f"Adapter '{key}' is already registered")
        self._adapters[key] = adapter

    def get(self, adapter_key: str) -> Adapter:
        """Resolve an adapter by key, raising AdapterNotFoundError if missing."""
        try:
            return self._adapters[adapter_key]
        except KeyError as exc:
            raise AdapterNotFoundError(f"Unknown adapter_key: {adapter_key}") from exc

    def list_adapters(self) -> list[Adapter]:
        """Return all registered adapters in registration order."""
        return list(self._adapters.values())

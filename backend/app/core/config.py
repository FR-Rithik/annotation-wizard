"""Application configuration loaded from environment variables (SPEC.md §12.2)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Annotation Wizard"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/annotation_wizard"
    data_dir: Path = Path("./data")

    secret_key: str = "dev-insecure-change-me-in-production-32bytes"
    cookie_secure: bool = False
    cookie_name: str = "aw_session"
    csrf_cookie_name: str = "aw_csrf"
    csrf_header_name: str = "X-CSRF-Token"
    jwt_idle_minutes: int = 30
    jwt_absolute_hours: int = 8

    allowed_origins: str = "http://localhost:5173,http://localhost:8080"

    # Upload & adapter limits (SPEC.md §2.4 & §5.3)
    max_upload_mb: int = 100
    max_images: int = 500
    max_image_mb: int = 10
    max_image_pixels: int = 40_000_000
    max_zip_ratio: float = 20.0
    max_rows: int = 5000
    max_text_chars: int = 5000

    # Worker & scheduler (SPEC.md §6.5 & §12.2)
    worker_concurrency: int = 2
    worker_poll_seconds: float = 1.0
    heartbeat_seconds: int = 10
    stall_seconds: int = 120
    item_timeout_seconds: int = 30
    max_item_failure_rate: float = 0.5
    min_items_for_failure_rate: int = 10

    # Retention & demo quotas (SPEC.md §10.2 & §12.2)
    dataset_ttl_days: int = 30
    export_ttl_days: int = 30
    demo_ttl_hours: int = 24
    demo_max_images: int = 20
    demo_max_rows: int = 100
    demo_max_active_runs: int = 1

    # Bootstrap admin
    bootstrap_admin_email: str | None = Field(default=None)
    bootstrap_admin_password: str | None = Field(default=None)

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

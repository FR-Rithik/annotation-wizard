"""Application configuration loaded from environment variables (SPEC.md §12.2)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Annotation Wizard"
    environment: str = "development"
    service_role: str = "api"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://aw_app:aw_app_dev_password@localhost:5432/annotation_wizard"
    migration_database_url: str | None = None
    worker_database_url: str = (
        "postgresql+psycopg://aw_worker:aw_worker_dev_password@localhost:5432/annotation_wizard"
    )
    app_db_password: str = "aw_app_dev_password"
    worker_db_password: str = "aw_worker_dev_password"
    maintenance_db_password: str = "aw_maintenance_dev_password"
    data_dir: Path = Path("./data")

    secret_key: str = "dev-insecure-change-me-in-production-32bytes"
    cookie_secure: bool = False
    cookie_name: str = "aw_session"
    csrf_cookie_name: str = "aw_csrf"
    csrf_header_name: str = "X-CSRF-Token"
    jwt_idle_minutes: int = 30
    jwt_absolute_hours: int = 8
    auth_rate_limit_ip_attempts: int = Field(default=30, ge=1, le=10000)
    auth_rate_limit_account_attempts: int = Field(default=8, ge=1, le=10000)
    auth_rate_limit_window_seconds: int = Field(default=900, ge=1, le=86400)
    password_reset_token_minutes: int = Field(default=30, ge=1, le=1440)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from_email: str | None = None
    public_base_url: str = "http://localhost:8080"

    allowed_origins: str = "http://localhost:5173,http://localhost:8080"

    # Upload & adapter limits (SPEC.md §2.4 & §5.3)
    max_upload_mb: int = 100
    max_zip_members: int = Field(default=1000, ge=1, le=10000)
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
    maintenance_interval_seconds: int = Field(default=60, ge=1, le=86400)

    # Retention & demo quotas (SPEC.md §10.2 & §12.2)
    dataset_ttl_days: int = 30
    export_ttl_days: int = 30
    demo_ttl_hours: int = 24
    demo_max_images: int = 20
    demo_max_rows: int = 100
    demo_max_active_runs: int = 1
    retention_batch_size: int = Field(default=100, ge=1, le=10000)

    # Bootstrap admin
    bootstrap_admin_email: str | None = Field(default=None)
    bootstrap_admin_password: str | None = Field(default=None)

    @model_validator(mode="after")
    def validate_production_security(self) -> Settings:
        if self.environment.lower() not in {"production", "prod"}:
            return self
        if len(self.secret_key) < 32 or self.secret_key.startswith(
            ("dev-insecure-", "dev-secret-key-", "local-only-", "change-me")
        ):
            raise ValueError("SECRET_KEY must be a unique value of at least 32 characters")
        if not self.cookie_secure:
            raise ValueError("COOKIE_SECURE must be enabled outside local development")
        if self.service_role == "worker":
            if self.worker_db_password == "aw_worker_dev_password" or (
                self.worker_db_password.startswith("local-")
            ):
                raise ValueError("WORKER_DB_PASSWORD must be changed outside local development")
            if len(self.worker_db_password) < 24:
                raise ValueError("WORKER_DB_PASSWORD must be at least 24 characters")
        elif self.service_role == "api":
            if self.app_db_password == "aw_app_dev_password" or self.app_db_password.startswith(
                "local-"
            ):
                raise ValueError("APP_DB_PASSWORD must be changed outside local development")
            if len(self.app_db_password) < 24:
                raise ValueError("APP_DB_PASSWORD must be at least 24 characters")
            if not self.smtp_host or not self.smtp_from_email:
                raise ValueError("SMTP_HOST and SMTP_FROM_EMAIL are required in production")
            if any(
                "localhost" in origin or "127.0.0.1" in origin
                for origin in self.allowed_origins_list
            ):
                raise ValueError("ALLOWED_ORIGINS must use deployment origins in production")
            if not self.public_base_url.startswith("https://"):
                raise ValueError("PUBLIC_BASE_URL must use HTTPS in production")
        elif self.service_role == "migration":
            if not self.migration_database_url:
                raise ValueError("MIGRATION_DATABASE_URL is required in production")
            migration_password = make_url(self.migration_database_url).password or ""
            if (
                not migration_password
                or migration_password == "postgres"
                or migration_password.startswith("local-")
            ):
                raise ValueError("MIGRATION_DATABASE_URL must use a deployment credential")
            for name, password in (
                ("APP_DB_PASSWORD", self.app_db_password),
                ("WORKER_DB_PASSWORD", self.worker_db_password),
                ("MAINTENANCE_DB_PASSWORD", self.maintenance_db_password),
            ):
                if password.startswith("local-") or password.endswith("_dev_password"):
                    raise ValueError(f"{name} must be changed outside local development")
                if len(password) < 24:
                    raise ValueError(f"{name} must be at least 24 characters")
            if not self.bootstrap_admin_email or not self.bootstrap_admin_password:
                raise ValueError("Bootstrap admin credentials must be configured for migrations")
            if len(self.bootstrap_admin_password) < 10 or self.bootstrap_admin_password.startswith(
                "local-"
            ):
                raise ValueError("BOOTSTRAP_ADMIN_PASSWORD must be changed for deployment")
        else:
            raise ValueError("SERVICE_ROLE must be 'api', 'worker', or 'migration'")
        return self

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

"""Apply configured runtime-role passwords using the privileged migration URL."""

from __future__ import annotations

from sqlalchemy import create_engine

from app.core.config import get_settings


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def rotate_runtime_role_passwords() -> None:
    settings = get_settings()
    if not settings.migration_database_url:
        raise RuntimeError("MIGRATION_DATABASE_URL is required to rotate database roles")
    role_passwords = (
        ("aw_app", settings.app_db_password),
        ("aw_worker", settings.worker_db_password),
        ("aw_maintenance", settings.maintenance_db_password),
    )
    engine = create_engine(settings.migration_database_url, pool_pre_ping=True)
    try:
        with engine.begin() as connection:
            for role, password in role_passwords:
                connection.exec_driver_sql(
                    f"ALTER ROLE {role} WITH PASSWORD {_sql_literal(password)}"
                )
    finally:
        engine.dispose()


if __name__ == "__main__":
    rotate_runtime_role_passwords()

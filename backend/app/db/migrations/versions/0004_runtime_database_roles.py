"""Use separate least-privilege roles for the API and worker.

Revision ID: 0004_runtime_roles
Revises: 0003_audit_append_only
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.core.config import get_settings

revision: str = "0004_runtime_roles"
down_revision: str | Sequence[str] | None = "0003_audit_append_only"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    settings = get_settings()
    app_password = _sql_literal(settings.app_db_password)
    worker_password = _sql_literal(settings.worker_db_password)

    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aw_app') THEN
                CREATE ROLE aw_app NOLOGIN;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aw_worker') THEN
                CREATE ROLE aw_worker NOLOGIN;
            END IF;
        END
        $$;
        """
    )
    op.execute(
        "ALTER ROLE aw_app WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        f"NOINHERIT NOREPLICATION PASSWORD {app_password}"
    )
    op.execute(
        "ALTER ROLE aw_worker WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        f"NOINHERIT NOREPLICATION PASSWORD {worker_password}"
    )
    op.execute("GRANT USAGE ON SCHEMA public TO aw_app, aw_worker")
    op.execute(
        """
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            users, models, model_versions, datasets, dataset_items,
            runs, run_items, annotations, exports, run_events
        TO aw_app, aw_worker
        """
    )
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO aw_app, aw_worker")
    op.execute("REVOKE ALL PRIVILEGES ON audit_logs FROM PUBLIC, aw_app, aw_worker")
    op.execute("GRANT SELECT, INSERT ON audit_logs TO aw_app, aw_worker")
    op.execute(
        """
        DO $$
        DECLARE
            migration_owner text := current_user;
            database_name text := current_database();
        BEGIN
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO aw_app, aw_worker',
                migration_owner
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'GRANT USAGE, SELECT ON SEQUENCES TO aw_app, aw_worker',
                migration_owner
            );
            EXECUTE format(
                'GRANT CONNECT ON DATABASE %I TO aw_app, aw_worker',
                database_name
            );
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            migration_owner text := current_user;
            database_name text := current_database();
        BEGIN
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM aw_worker',
                migration_owner
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'REVOKE USAGE, SELECT ON SEQUENCES FROM aw_worker',
                migration_owner
            );
            EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM aw_worker', database_name);
        END
        $$;
        """
    )
    op.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM aw_worker")
    op.execute("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM aw_worker")
    op.execute("REVOKE ALL PRIVILEGES ON SCHEMA public FROM aw_worker")
    op.execute("DROP ROLE IF EXISTS aw_worker")

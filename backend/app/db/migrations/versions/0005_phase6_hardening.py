"""Add password reset state and export completion metrics.

Revision ID: 0005_phase6_hardening
Revises: 0004_runtime_roles
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.config import get_settings

revision: str = "0005_phase6_hardening"
down_revision: str | Sequence[str] | None = "0004_runtime_roles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    settings = get_settings()
    maintenance_password = "'" + settings.maintenance_db_password.replace("'", "''") + "'"
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aw_maintenance') THEN
                CREATE ROLE aw_maintenance NOLOGIN;
            END IF;
        END
        $$;
        """
    )
    op.execute(
        "ALTER ROLE aw_maintenance WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        f"NOINHERIT NOREPLICATION PASSWORD {maintenance_password}"
    )
    op.execute("GRANT USAGE ON SCHEMA public TO aw_maintenance")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO aw_maintenance")
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO aw_maintenance")
    op.execute(
        """
        DO $$
        DECLARE
            migration_owner text := current_user;
            database_name text := current_database();
        BEGIN
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'GRANT SELECT ON TABLES TO aw_maintenance',
                migration_owner
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'GRANT USAGE, SELECT ON SEQUENCES TO aw_maintenance',
                migration_owner
            );
            EXECUTE format('GRANT CONNECT ON DATABASE %I TO aw_maintenance', database_name);
        END
        $$;
        """
    )

    op.add_column(
        "users",
        sa.Column("auth_version", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("exports", sa.Column("completed_at", sa.DateTime(timezone=True)))
    op.create_table(
        "password_reset_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_password_reset_tokens_user",
        "password_reset_tokens",
        ["user_id", "created_at"],
    )
    op.create_index(
        "ix_password_reset_tokens_expiry", "password_reset_tokens", ["expires_at"]
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON password_reset_tokens TO aw_app")
    op.execute("GRANT DELETE ON password_reset_tokens TO aw_worker")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE migration_owner text := current_user;
        BEGIN
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'REVOKE SELECT ON TABLES FROM aw_maintenance',
                migration_owner
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'REVOKE USAGE, SELECT ON SEQUENCES FROM aw_maintenance',
                migration_owner
            );
        END
        $$;
        """
    )
    op.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM aw_maintenance")
    op.execute("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM aw_maintenance")
    op.execute("REVOKE ALL PRIVILEGES ON SCHEMA public FROM aw_maintenance")
    op.execute("DROP ROLE IF EXISTS aw_maintenance")
    op.drop_index("ix_password_reset_tokens_expiry", table_name="password_reset_tokens")
    op.drop_index("ix_password_reset_tokens_user", table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")
    op.drop_column("exports", "completed_at")
    op.drop_column("users", "auth_version")

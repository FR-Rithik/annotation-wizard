"""Enforce append-only audit_logs via trigger and application DB role privileges.

Revision ID: 0003_audit_append_only
Revises: 0002_original_immutable
Create Date: 2026-12-02 00:03:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_audit_append_only"
down_revision: str | Sequence[str] | None = "0002_original_immutable"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only; % is not permitted', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_logs_append_only
        BEFORE UPDATE OR DELETE ON audit_logs
        FOR EACH ROW
        EXECUTE FUNCTION prevent_audit_log_mutation();
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aw_app') THEN
                CREATE ROLE aw_app LOGIN PASSWORD 'aw_app_dev_password';
            END IF;
        END
        $$;
        """
    )
    op.execute(
        """
        GRANT USAGE ON SCHEMA public TO aw_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            users, models, model_versions, datasets, dataset_items,
            runs, run_items, annotations, exports, run_events
        TO aw_app;
        GRANT SELECT, INSERT ON audit_logs TO aw_app;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO aw_app;
        """
    )


def downgrade() -> None:
    op.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM aw_app;")
    op.execute("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM aw_app;")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs;")
    op.execute("DROP FUNCTION IF EXISTS prevent_audit_log_mutation();")

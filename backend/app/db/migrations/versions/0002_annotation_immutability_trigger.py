"""Add PostgreSQL trigger enforcing annotations.original immutability.

Revision ID: 0002_original_immutable
Revises: 0001_initial
Create Date: 2026-12-02 00:02:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_original_immutable"
down_revision: str | Sequence[str] | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_annotation_original_update()
        RETURNS TRIGGER AS $$
        BEGIN
            IF NEW.original IS DISTINCT FROM OLD.original THEN
                RAISE EXCEPTION 'annotations.original is immutable after creation';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_annotations_original_immutable
        BEFORE UPDATE ON annotations
        FOR EACH ROW
        EXECUTE FUNCTION prevent_annotation_original_update();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_annotations_original_immutable ON annotations;")
    op.execute("DROP FUNCTION IF EXISTS prevent_annotation_original_update();")

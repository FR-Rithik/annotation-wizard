"""Phase 5 integration tests for audit privileges, review summaries, and history APIs."""

from __future__ import annotations

import os
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.db.models import (
    Annotation,
    AuditLog,
    Dataset,
    DatasetItem,
    Model,
    ModelVersion,
    Run,
    RunEvent,
    RunItem,
    User,
)
from app.db.seed import seed_initial_data
from app.db.session import get_engine, get_session_factory
from app.main import create_app

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")
TEST_PASSWORD = "PhaseFiveTestPass123!"


@pytest.fixture(scope="module")
def pg_env(tmp_path_factory: pytest.TempPathFactory) -> Generator[Settings, None, None]:
    if TEST_DB_URL is None:
        pytest.skip(
            "Set TEST_DATABASE_URL to a disposable PostgreSQL database for integration tests"
        )
    assert TEST_DB_URL is not None

    os.environ["DATABASE_URL"] = TEST_DB_URL
    os.environ["MIGRATION_DATABASE_URL"] = TEST_DB_URL
    os.environ["DATA_DIR"] = str(tmp_path_factory.mktemp("phase5_data"))
    os.environ["BOOTSTRAP_ADMIN_EMAIL"] = "admin@example.com"
    os.environ["BOOTSTRAP_ADMIN_PASSWORD"] = "AdminPass123!"
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()

    engine = get_engine()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"PostgreSQL not available at TEST_DATABASE_URL: {exc}")

    from alembic import command
    from alembic.config import Config

    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "app" / "db" / "migrations"))
    command.upgrade(alembic_cfg, "head")

    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE audit_logs, run_events, exports, annotations, run_items, runs, "
                "dataset_items, datasets, model_versions, models, users RESTART IDENTITY CASCADE"
            )
        )
    seed_initial_data()
    yield get_settings()

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()


def _create_review_fixture() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    owner_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    dataset_item_id = uuid.uuid4()
    run_id = uuid.uuid4()
    run_item_id = uuid.uuid4()
    annotation_id = uuid.uuid4()

    with get_session_factory()() as db:
        model_version = db.scalar(
            select(ModelVersion)
            .join(Model, Model.id == ModelVersion.model_id)
            .where(Model.task_type == "image_detection", ModelVersion.status == "active")
            .limit(1)
        )
        assert model_version is not None
        label_id = int(next(iter(model_version.label_map)))
        label = model_version.label_map[str(label_id)]
        now = datetime.now(UTC)

        owner = User(
            id=owner_id,
            email="phase5-owner@example.test",
            password_hash=hash_password(TEST_PASSWORD),
            display_name="Phase 5 Owner",
            role="user",
            is_active=True,
        )
        admin = User(
            id=admin_id,
            email="phase5-admin@example.test",
            password_hash=hash_password(TEST_PASSWORD),
            display_name="Phase 5 Admin",
            role="admin",
            is_active=True,
        )
        dataset = Dataset(
            id=dataset_id,
            owner_id=owner_id,
            name="Phase 5 test dataset",
            data_type="image",
            status="ready",
            source_filename="phase5.zip",
            item_count=1,
            size_bytes=1,
        )
        item = DatasetItem(
            id=dataset_item_id,
            dataset_id=dataset_id,
            ordinal=0,
            storage_key="datasets/phase5/0.jpg",
            item_metadata={"width": 100, "height": 100},
            sha256="a" * 64,
        )
        run = Run(
            id=run_id,
            owner_id=owner_id,
            dataset_id=dataset_id,
            model_version_id=model_version.id,
            status="completed",
            review_status="not_started",
            params={},
            items_total=1,
            items_done=1,
            items_failed=0,
            created_at=now,
            queued_at=now,
            finished_at=now,
        )
        run_item = RunItem(
            id=run_item_id,
            run_id=run_id,
            dataset_item_id=dataset_item_id,
            status="succeeded",
            review_status="pending",
        )
        payload = {
            "label_id": label_id,
            "label": label,
            "box": {"x_min": 1.0, "y_min": 1.0, "x_max": 10.0, "y_max": 10.0},
            "score": 0.9,
        }
        annotation = Annotation(
            id=annotation_id,
            run_item_id=run_item_id,
            kind="bbox",
            original=payload,
            current=payload,
            status="unchanged",
            confidence=0.9,
            schema_version=1,
            updated_by=owner_id,
            updated_at=now,
        )
        queued_event = RunEvent(
            run_id=run_id,
            event_type="queued",
            message="Phase 5 test run queued.",
            payload={"items_total": 1},
            created_at=now,
        )
        db.add_all([owner, admin])
        db.flush()
        db.add(dataset)
        db.flush()
        db.add(item)
        db.flush()
        db.add(run)
        db.flush()
        db.add(run_item)
        db.flush()
        db.add_all([annotation, queued_event])
        db.commit()

    return owner_id, admin_id, run_id, run_item_id, annotation_id


def test_phase5_roles_review_summaries_and_history_apis(pg_env: Settings) -> None:
    settings = pg_env
    for role, password in (
        ("aw_app", settings.app_db_password),
        ("aw_worker", settings.worker_db_password),
    ):
        role_url = make_url(TEST_DB_URL or "").set(username=role, password=password)
        role_engine = get_engine(role_url.render_as_string(hide_password=False))
        try:
            with role_engine.connect() as conn:
                assert conn.scalar(text("SELECT current_user")) == role
                assert conn.scalar(
                    text("SELECT has_table_privilege(current_user, 'public.audit_logs', 'SELECT')")
                )
                assert conn.scalar(
                    text("SELECT has_table_privilege(current_user, 'public.audit_logs', 'INSERT')")
                )
                assert not conn.scalar(
                    text("SELECT has_table_privilege(current_user, 'public.audit_logs', 'UPDATE')")
                )
                assert not conn.scalar(
                    text("SELECT has_table_privilege(current_user, 'public.audit_logs', 'DELETE')")
                )
            for statement in (
                "UPDATE audit_logs SET action = action WHERE id = -1",
                "DELETE FROM audit_logs WHERE id = -1",
            ):
                with pytest.raises(DBAPIError):
                    with role_engine.begin() as conn:
                        conn.execute(text(statement))
        finally:
            role_engine.dispose()

    app_url = make_url(TEST_DB_URL or "").set(
        username="aw_app", password=settings.app_db_password
    )
    os.environ["DATABASE_URL"] = app_url.render_as_string(hide_password=False)
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()

    owner_id, admin_id, run_id, _run_item_id, annotation_id = _create_review_fixture()
    owner_client = TestClient(create_app())
    admin_client = TestClient(create_app())
    for client, email in (
        (owner_client, "phase5-owner@example.test"),
        (admin_client, "phase5-admin@example.test"),
    ):
        response = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": TEST_PASSWORD},
        )
        assert response.status_code == 200

    with get_session_factory()() as db:
        annotation = db.get(Annotation, annotation_id)
        assert annotation is not None
        expected_updated_at = annotation.updated_at.isoformat()

    first_edit: dict[str, Any] = {
        "label_id": 0,
        "label": "D00",
        "box": {"x_min": 2.0, "y_min": 1.0, "x_max": 10.0, "y_max": 10.0},
    }
    first_response = owner_client.patch(
        f"/api/v1/annotations/{annotation_id}",
        json={"expected_updated_at": expected_updated_at, "current": first_edit},
        headers={"X-CSRF-Token": owner_client.cookies.get("aw_csrf", "")},
    )
    assert first_response.status_code == 200
    second_edit = {**first_edit, "box": {**first_edit["box"], "x_min": 3.0}}
    second_response = owner_client.patch(
        f"/api/v1/annotations/{annotation_id}",
        json={
            "expected_updated_at": first_response.json()["updated_at"],
            "current": second_edit,
        },
        headers={"X-CSRF-Token": owner_client.cookies.get("aw_csrf", "")},
    )
    assert second_response.status_code == 200

    with get_session_factory()() as db:
        saved_annotation = db.get(Annotation, annotation_id)
        assert saved_annotation is not None
        assert saved_annotation.current == second_edit
        assert saved_annotation.status == "edited"
        review_events = list(
            db.scalars(
                select(RunEvent).where(
                    RunEvent.run_id == run_id,
                    RunEvent.event_type == "review_saved",
                )
            ).all()
        )
        review_audits = list(
            db.scalars(
                select(AuditLog).where(
                    AuditLog.action == "review.saved",
                    AuditLog.entity_id == str(run_id),
                )
            ).all()
        )
        assert len(review_events) == 1
        assert len(review_audits) == 1
        assert review_events[0].payload["edited"] == 1

    first_events = owner_client.get(f"/api/v1/runs/{run_id}/events?limit=1")
    assert first_events.status_code == 200
    first_page = first_events.json()
    assert first_page["has_more"] is True
    assert first_page["items"][0]["event_type"] == "review_saved"
    older_events = owner_client.get(
        f"/api/v1/runs/{run_id}/events?limit=1&cursor={first_page['next_cursor']}"
    )
    assert older_events.status_code == 200
    assert older_events.json()["items"][0]["event_type"] == "queued"
    assert owner_client.get(f"/api/v1/runs/{run_id}/events?cursor=bad").status_code == 400
    assert admin_client.get(f"/api/v1/runs/{run_id}/events").status_code == 404

    admin_view = admin_client.get(f"/api/v1/admin/runs/{run_id}/items")
    assert admin_view.status_code == 200

    now = datetime.now(UTC)
    review_logs = admin_client.get(
        "/api/v1/admin/audit-logs",
        params={
            "actor_id": str(owner_id),
            "action": "review.saved",
            "entity_type": "run",
            "entity_id": str(run_id),
            "from": (now - timedelta(minutes=10)).isoformat(),
            "to": (now + timedelta(minutes=1)).isoformat(),
            "limit": 1,
        },
    )
    assert review_logs.status_code == 200
    assert len(review_logs.json()["items"]) == 1
    assert review_logs.json()["items"][0]["action"] == "review.saved"

    access_logs = admin_client.get(
        "/api/v1/admin/audit-logs",
        params={"actor_id": str(admin_id), "action": "admin.view_user_data"},
    )
    assert access_logs.status_code == 200
    assert any(log["entity_id"] == str(run_id) for log in access_logs.json()["items"])

    audit_page_one = admin_client.get("/api/v1/admin/audit-logs?limit=1")
    assert audit_page_one.status_code == 200
    assert audit_page_one.json()["has_more"] is True
    audit_page_two = admin_client.get(
        "/api/v1/admin/audit-logs",
        params={"limit": 1, "cursor": audit_page_one.json()["next_cursor"]},
    )
    assert audit_page_two.status_code == 200
    assert audit_page_one.json()["items"][0]["id"] != audit_page_two.json()["items"][0]["id"]

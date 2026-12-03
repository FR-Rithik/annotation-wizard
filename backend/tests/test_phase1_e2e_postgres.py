"""Phase 1 end-to-end integration test against real PostgreSQL + worker + ONNX."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.adapters.default_registry import get_adapter_registry
from app.core.config import Settings, get_settings
from app.db.seed import seed_initial_data
from app.db.session import get_engine, get_session_factory
from app.main import create_app
from app.storage.local import LocalStorageBackend
from app.worker.processor import claim_next_run, execute_run, process_one_dataset

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")
FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture(scope="module")
def pg_env(tmp_path_factory: pytest.TempPathFactory) -> Generator[Settings, None, None]:
    if TEST_DB_URL is None:
        pytest.skip(
            "Set TEST_DATABASE_URL to a disposable PostgreSQL database for integration tests"
        )
    assert TEST_DB_URL is not None
    data_dir = tmp_path_factory.mktemp("pg_data")
    os.environ["DATABASE_URL"] = TEST_DB_URL
    os.environ["MIGRATION_DATABASE_URL"] = TEST_DB_URL
    os.environ["DATA_DIR"] = str(data_dir)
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
        pytest.skip(f"PostgreSQL not available at {TEST_DB_URL}: {exc}")

    # Run alembic migrations cleanly
    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    alembic_cfg.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "app" / "db" / "migrations")
    )
    command.upgrade(alembic_cfg, "head")

    # Clean tables for repeatable test runs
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


def test_phase1_upload_run_and_predictions_e2e(pg_env: Settings) -> None:
    app = create_app()
    client_a = TestClient(app)
    client_b = TestClient(app)

    # 1. Register User A & User B
    r_a = client_a.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com",
            "password": "StrongPassword123!",
            "display_name": "Alice",
        },
    )
    assert r_a.status_code == 201, r_a.text
    csrf_a = client_a.cookies.get("aw_csrf")
    assert csrf_a

    r_b = client_b.post(
        "/api/v1/auth/register",
        json={
            "email": "bob@example.com",
            "password": "StrongPassword123!",
            "display_name": "Bob",
        },
    )
    assert r_b.status_code == 201

    # 2. List active models
    models_resp = client_a.get("/api/v1/models")
    assert models_resp.status_code == 200
    models = models_resp.json()
    assert len(models) >= 1
    version_id = models[0]["versions"][0]["id"]

    # 3. Upload ZIP dataset as Alice
    zip_bytes = (FIXTURES_DIR / "sample_dataset.zip").read_bytes()
    up_resp = client_a.post(
        "/api/v1/datasets",
        headers={"X-CSRF-Token": csrf_a},
        data={"name": "Road Batch 1", "data_type": "image"},
        files={"file": ("sample_dataset.zip", zip_bytes, "application/zip")},
    )
    assert up_resp.status_code == 202, up_resp.text
    dataset_id = up_resp.json()["id"]
    assert up_resp.json()["status"] == "validating"

    # 4. Worker ingests dataset
    storage = LocalStorageBackend(pg_env.data_dir)
    registry = get_adapter_registry()
    session_factory = get_session_factory()
    assert process_one_dataset(session_factory, storage, registry, pg_env) is True

    ds_resp = client_a.get(f"/api/v1/datasets/{dataset_id}")
    assert ds_resp.status_code == 200
    assert ds_resp.json()["status"] == "ready"
    assert ds_resp.json()["item_count"] > 0

    # 5. Foreign user gets 404 (not 403)
    assert client_b.get(f"/api/v1/datasets/{dataset_id}").status_code == 404

    # 6. Create run as Alice
    run_resp = client_a.post(
        "/api/v1/runs",
        headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "run-key-1"},
        json={"dataset_id": dataset_id, "model_version_id": version_id, "params": {}},
    )
    assert run_resp.status_code == 202, run_resp.text
    run_id = run_resp.json()["id"]

    # Idempotency check returns same run
    run_resp_dup = client_a.post(
        "/api/v1/runs",
        headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "run-key-1"},
        json={"dataset_id": dataset_id, "model_version_id": version_id, "params": {}},
    )
    assert run_resp_dup.json()["id"] == run_id

    # 7. Worker claims & executes run
    with session_factory() as db:
        claimed_id = claim_next_run(db, "test-worker")
    assert claimed_id is not None
    assert str(claimed_id) == run_id
    execute_run(
        claimed_id,
        session_factory=session_factory,
        storage=storage,
        registry=registry,
        settings=pg_env,
    )

    # 8. Check completed status & predictions
    run_after = client_a.get(f"/api/v1/runs/{run_id}")
    assert run_after.status_code == 200
    assert run_after.json()["status"] == "completed"
    assert run_after.json()["items_done"] == ds_resp.json()["item_count"]

    items_resp = client_a.get(f"/api/v1/runs/{run_id}/items")
    assert items_resp.status_code == 200
    items = items_resp.json()["items"]
    assert len(items) == ds_resp.json()["item_count"]
    assert any(len(it["annotations"]) > 0 for it in items)

    # Foreign user gets 404 on run
    assert client_b.get(f"/api/v1/runs/{run_id}").status_code == 404

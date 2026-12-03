"""Phase 4 tests: admin model registry, role access matrix, immutability, demo quotas, stats."""

from __future__ import annotations

import json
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
    data_dir = tmp_path_factory.mktemp("pg_data_p4")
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

    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    alembic_cfg.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "app" / "db" / "migrations")
    )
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


def test_phase4_admin_registry_roles_and_user_run(pg_env: Settings) -> None:
    app = create_app()
    guest = TestClient(app)
    admin_client = TestClient(app)
    user_client = TestClient(app)
    demo_client = TestClient(app)

    # 1. Guest blocked
    assert guest.get("/api/v1/admin/adapters").status_code == 401
    assert guest.get("/api/v1/models").status_code == 401

    # 2. Admin logs in
    assert (
        admin_client.post(
            "/api/v1/auth/login",
            json={"email": "admin@example.com", "password": "AdminPass123!"},
        ).status_code
        == 200
    )
    admin_csrf = admin_client.cookies.get("aw_csrf")
    assert admin_csrf

    # 3. Register regular user -> 403 on admin endpoints
    assert (
        user_client.post(
            "/api/v1/auth/register",
            json={
                "email": "u1@example.com",
                "password": "StrongPassword123!",
                "display_name": "U1",
            },
        ).status_code
        == 201
    )
    user_csrf = user_client.cookies.get("aw_csrf")
    assert user_csrf
    assert user_client.get("/api/v1/admin/adapters").status_code == 403

    # 4. Admin creates a new model + rejects pickle + validates config + uploads ONNX + activates
    m_resp = admin_client.post(
        "/api/v1/admin/models",
        headers={"X-CSRF-Token": admin_csrf},
        json={
            "slug": "road-v2",
            "name": "Road Damage v2",
            "description": "Custom registered model",
            "task_type": "image_detection",
            "adapter_key": "yolo_detection",
        },
    )
    assert m_resp.status_code == 201, m_resp.text
    model_id = m_resp.json()["id"]

    # Pickle rejected
    pkl_resp = admin_client.post(
        f"/api/v1/admin/models/{model_id}/versions",
        headers={"X-CSRF-Token": admin_csrf},
        data={
            "version": "2.0.0",
            "label_map": json.dumps({"0": "D00", "1": "D10", "2": "D20", "3": "D40"}),
            "config": "{}",
        },
        files={"file": ("bad.pkl", b"pickle-bytes", "application/octet-stream")},
    )
    assert pkl_resp.status_code == 400

    # Valid ONNX uploaded as draft
    onnx_bytes = (FIXTURES_DIR / "road_damage_best.onnx").read_bytes()
    v_resp = admin_client.post(
        f"/api/v1/admin/models/{model_id}/versions",
        headers={"X-CSRF-Token": admin_csrf},
        data={
            "version": "2.0.0",
            "label_map": json.dumps({"0": "D00", "1": "D10", "2": "D20", "3": "D40"}),
            "config": json.dumps({"input_size": 640, "conf_threshold": 0.25}),
        },
        files={"file": ("road_v2.onnx", onnx_bytes, "application/octet-stream")},
    )
    assert v_resp.status_code == 201, v_resp.text
    version_id = v_resp.json()["id"]
    assert v_resp.json()["status"] == "draft"

    # Draft is NOT in user's GET /models
    user_models_before = user_client.get("/api/v1/models").json()
    assert not any(m["slug"] == "road-v2" for m in user_models_before)

    # Admin activates (runs smoke_test)
    act = admin_client.post(
        f"/api/v1/admin/model-versions/{version_id}/activate",
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert act.status_code == 200, act.text
    assert act.json()["status"] == "active"

    # Now user sees road-v2 without any deploy and can run it
    user_models_after = user_client.get("/api/v1/models").json()
    assert any(m["slug"] == "road-v2" for m in user_models_after)

    zip_bytes = (FIXTURES_DIR / "sample_dataset.zip").read_bytes()
    ds_id = user_client.post(
        "/api/v1/datasets",
        headers={"X-CSRF-Token": user_csrf},
        data={"name": "Admin-Model Test", "data_type": "image"},
        files={"file": ("sample_dataset.zip", zip_bytes, "application/zip")},
    ).json()["id"]

    storage = LocalStorageBackend(pg_env.data_dir)
    registry = get_adapter_registry()
    session_factory = get_session_factory()
    assert process_one_dataset(session_factory, storage, registry, pg_env) is True

    run_resp = user_client.post(
        "/api/v1/runs",
        headers={"X-CSRF-Token": user_csrf},
        json={"dataset_id": ds_id, "model_version_id": version_id, "params": {}},
    )
    assert run_resp.status_code == 202
    run_id = run_resp.json()["id"]

    with session_factory() as db:
        claimed = claim_next_run(db, "p4-worker")
    assert claimed is not None
    execute_run(
        claimed,
        session_factory=session_factory,
        storage=storage,
        registry=registry,
        settings=pg_env,
    )

    # 5. Model version is now immutable
    mut = admin_client.patch(
        f"/api/v1/admin/model-versions/{version_id}",
        headers={"X-CSRF-Token": admin_csrf},
        json={"config": {"conf_threshold": 0.5}},
    )
    assert mut.status_code == 409

    # 6. Review quality signals
    items = user_client.get(f"/api/v1/runs/{run_id}/items").json()["items"]
    user_client.post(
        f"/api/v1/runs/{run_id}/items/{items[0]['id']}/review",
        headers={"X-CSRF-Token": user_csrf},
        json={"review_status": "reviewed"},
    )
    stats = user_client.get(f"/api/v1/runs/{run_id}/stats")
    assert stats.status_code == 200
    assert stats.json()["reviewed_items"] == 1

    # 7. Admin read-only visibility + cannot edit user's annotation
    assert admin_client.get("/api/v1/admin/runs").status_code == 200
    assert admin_client.get(f"/api/v1/admin/runs/{run_id}/items").status_code == 200
    ann = next(it["annotations"][0] for it in items if it["annotations"])
    assert (
        admin_client.delete(
            f"/api/v1/annotations/{ann['id']}", headers={"X-CSRF-Token": admin_csrf}
        ).status_code
        == 404
    )

    # 8. Demo user quota (1 active run)
    du = admin_client.post(
        "/api/v1/admin/users",
        headers={"X-CSRF-Token": admin_csrf},
        json={
            "email": "demo@example.com",
            "password": "DemoPassword123!",
            "display_name": "Demo",
            "role": "demo",
        },
    )
    assert du.status_code == 201
    demo_client.post(
        "/api/v1/auth/login",
        json={"email": "demo@example.com", "password": "DemoPassword123!"},
    )
    demo_csrf = demo_client.cookies.get("aw_csrf")
    assert demo_csrf
    demo_ds = demo_client.post(
        "/api/v1/datasets",
        headers={"X-CSRF-Token": demo_csrf},
        data={"name": "Demo DS", "data_type": "image"},
        files={"file": ("sample_dataset.zip", zip_bytes, "application/zip")},
    ).json()["id"]
    assert process_one_dataset(session_factory, storage, registry, pg_env) is True

    r1 = demo_client.post(
        "/api/v1/runs",
        headers={"X-CSRF-Token": demo_csrf},
        json={"dataset_id": demo_ds, "model_version_id": version_id, "params": {}},
    )
    assert r1.status_code == 202
    r2 = demo_client.post(
        "/api/v1/runs",
        headers={"X-CSRF-Token": demo_csrf},
        json={"dataset_id": demo_ds, "model_version_id": version_id, "params": {}},
    )
    assert r2.status_code == 429

    # 9. Admin retires v2.0.0
    ret = admin_client.post(
        f"/api/v1/admin/model-versions/{version_id}/retire",
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert ret.status_code == 200
    assert ret.json()["status"] == "retired"

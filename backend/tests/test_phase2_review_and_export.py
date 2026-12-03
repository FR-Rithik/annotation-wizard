"""Phase 2 tests: annotation immutability trigger, review lifecycle, cancel/retry, and exports."""

from __future__ import annotations

import json
import os
import zipfile
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.adapters.base import (
    AnnotationKind,
    ExportAnnotationRecord,
    ExportRunContext,
    ItemWithAnnotations,
)
from app.adapters.default_registry import get_adapter_registry
from app.adapters.yolo_detection import YoloDetectionAdapter
from app.core.config import Settings, get_settings
from app.db.seed import seed_initial_data
from app.db.session import get_engine, get_session_factory
from app.main import create_app
from app.storage.local import LocalStorageBackend
from app.worker.processor import (
    claim_next_run,
    execute_run,
    process_one_dataset,
    process_one_export,
)

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")
FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


def test_yolo_adapter_export_formats(tmp_path: Path) -> None:
    adapter = YoloDetectionAdapter()
    run_ctx = ExportRunContext(
        run_id="run-1",
        dataset_name="road",
        model_name="Road",
        model_version="1.0.0",
        artifact_sha256="abc",
        label_map={0: "D00", 1: "D10"},
        scope="all",
        include_files=False,
    )
    items = [
        ItemWithAnnotations(
            ordinal=0,
            source_name="img0.jpg",
            review_status="reviewed",
            metadata={"width": 1000, "height": 500},
            annotations=[
                ExportAnnotationRecord(
                    kind=AnnotationKind.BBOX,
                    original={
                        "label_id": 0,
                        "label": "D00",
                        "box": {"x_min": 100, "y_min": 50, "x_max": 300, "y_max": 250},
                    },
                    current={
                        "label_id": 1,
                        "label": "D10",
                        "box": {"x_min": 100, "y_min": 50, "x_max": 300, "y_max": 250},
                    },
                    status="edited",
                    confidence=0.9,
                ),
                ExportAnnotationRecord(
                    kind=AnnotationKind.BBOX,
                    original={
                        "label_id": 0,
                        "label": "D00",
                        "box": {"x_min": 10, "y_min": 10, "x_max": 20, "y_max": 20},
                    },
                    current=None,
                    status="deleted",
                    confidence=0.4,
                ),
            ],
        ),
        ItemWithAnnotations(
            ordinal=1,
            source_name="img1.jpg",
            review_status="reviewed",
            metadata={"width": 800, "height": 600},
            annotations=[],
        ),
    ]

    # YOLO format
    yolo_dir = tmp_path / "yolo"
    res = adapter.export("yolo", run_ctx, items, yolo_dir)
    assert res.item_count == 2
    assert (yolo_dir / "data.yaml").is_file()
    lbl0 = (yolo_dir / "labels" / "00000_img0.txt").read_text(encoding="utf-8").strip().splitlines()
    assert len(lbl0) == 1  # deleted box excluded
    parts = lbl0[0].split()
    assert parts[0] == "1"
    cx, cy, bw, bh = (float(x) for x in parts[1:])
    assert cx == pytest.approx(0.2)
    assert cy == pytest.approx(0.3)
    assert bw == pytest.approx(0.2)
    assert bh == pytest.approx(0.4)
    assert (yolo_dir / "labels" / "00001_img1.txt").read_text(encoding="utf-8") == ""

    # COCO format
    coco_dir = tmp_path / "coco"
    adapter.export("coco", run_ctx, items, coco_dir)
    coco = json.loads((coco_dir / "annotations.json").read_text(encoding="utf-8"))
    assert len(coco["images"]) == 2
    assert len(coco["annotations"]) == 1
    assert coco["annotations"][0]["category_id"] == 2
    assert coco["annotations"][0]["bbox"] == [100.0, 50.0, 200.0, 200.0]

    # JSON format
    json_dir = tmp_path / "json"
    adapter.export("json", run_ctx, items, json_dir)
    canon = json.loads((json_dir / "annotations.json").read_text(encoding="utf-8"))
    assert len(canon["items"]) == 2
    assert canon["items"][0]["annotations"][0]["original"]["label"] == "D00"
    assert canon["items"][0]["annotations"][0]["current"]["label"] == "D10"


@pytest.fixture(scope="module")
def pg_env(tmp_path_factory: pytest.TempPathFactory) -> Generator[Settings, None, None]:
    if TEST_DB_URL is None:
        pytest.skip(
            "Set TEST_DATABASE_URL to a disposable PostgreSQL database for integration tests"
        )
    assert TEST_DB_URL is not None
    data_dir = tmp_path_factory.mktemp("pg_data_p2")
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


def test_phase2_review_lifecycle_trigger_and_export(pg_env: Settings, tmp_path: Path) -> None:
    app = create_app()
    client = TestClient(app)

    r = client.post(
        "/api/v1/auth/register",
        json={
            "email": "reviewer@example.com",
            "password": "StrongPassword123!",
            "display_name": "Reviewer",
        },
    )
    assert r.status_code == 201
    csrf = client.cookies.get("aw_csrf")
    assert csrf

    version_id = client.get("/api/v1/models").json()[0]["versions"][0]["id"]
    zip_bytes = (FIXTURES_DIR / "sample_dataset.zip").read_bytes()
    ds_id = client.post(
        "/api/v1/datasets",
        headers={"X-CSRF-Token": csrf},
        data={"name": "Review Batch", "data_type": "image"},
        files={"file": ("sample_dataset.zip", zip_bytes, "application/zip")},
    ).json()["id"]

    storage = LocalStorageBackend(pg_env.data_dir)
    registry = get_adapter_registry()
    session_factory = get_session_factory()
    assert process_one_dataset(session_factory, storage, registry, pg_env) is True

    # Cancel a queued run
    cancel_run_id = client.post(
        "/api/v1/runs",
        headers={"X-CSRF-Token": csrf},
        json={"dataset_id": ds_id, "model_version_id": version_id, "params": {}},
    ).json()["id"]
    c_resp = client.post(f"/api/v1/runs/{cancel_run_id}/cancel", headers={"X-CSRF-Token": csrf})
    assert c_resp.status_code == 200
    assert c_resp.json()["status"] == "cancelled"

    # Run inference on a new run
    run_id = client.post(
        "/api/v1/runs",
        headers={"X-CSRF-Token": csrf},
        json={"dataset_id": ds_id, "model_version_id": version_id, "params": {}},
    ).json()["id"]
    with session_factory() as db:
        claimed = claim_next_run(db, "p2-worker")
    assert claimed is not None
    execute_run(
        claimed,
        session_factory=session_factory,
        storage=storage,
        registry=registry,
        settings=pg_env,
    )

    items = client.get(f"/api/v1/runs/{run_id}/items").json()["items"]
    target_item = next(it for it in items if len(it["annotations"]) > 0)
    ann = target_item["annotations"][0]
    ann_id = ann["id"]
    orig_snapshot = ann["original"]

    # 1. Verify PostgreSQL trigger blocks direct UPDATE to annotations.original
    with session_factory() as db:
        with pytest.raises(DBAPIError):
            db.execute(
                text("UPDATE annotations SET original = '{\"hack\": true}'::jsonb WHERE id = :id"),
                {"id": ann_id},
            )
            db.commit()
        db.rollback()

    # 2. Edit annotation (PATCH) -> status = edited, original untouched, score stripped from current
    patch_resp = client.patch(
        f"/api/v1/annotations/{ann_id}",
        headers={"X-CSRF-Token": csrf},
        json={
            "expected_updated_at": ann["updated_at"],
            "current": {
                "label_id": 1,
                "label": "D10",
                "box": {"x_min": 10.0, "y_min": 10.0, "x_max": 50.0, "y_max": 50.0},
            },
        },
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["status"] == "edited"
    assert patched["original"] == orig_snapshot
    assert "score" not in patched["current"]

    # Stale expected_updated_at -> 409 Conflict
    conflict = client.patch(
        f"/api/v1/annotations/{ann_id}",
        headers={"X-CSRF-Token": csrf},
        json={
            "expected_updated_at": ann["updated_at"],
            "current": {
                "label_id": 1,
                "label": "D10",
                "box": {"x_min": 12.0, "y_min": 12.0, "x_max": 50.0, "y_max": 50.0},
            },
        },
    )
    assert conflict.status_code == 409

    # 3. Reset annotation -> status = unchanged
    reset_resp = client.post(f"/api/v1/annotations/{ann_id}/reset", headers={"X-CSRF-Token": csrf})
    assert reset_resp.status_code == 200
    assert reset_resp.json()["status"] == "unchanged"

    # 4. Add user annotation & delete it (hard delete)
    add_resp = client.post(
        f"/api/v1/runs/{run_id}/items/{target_item['id']}/annotations",
        headers={"X-CSRF-Token": csrf},
        json={
            "kind": "bbox",
            "current": {
                "label_id": 0,
                "label": "D00",
                "box": {"x_min": 5.0, "y_min": 5.0, "x_max": 25.0, "y_max": 25.0},
            },
        },
    )
    assert add_resp.status_code == 201
    added_id = add_resp.json()["id"]
    assert add_resp.json()["status"] == "added"
    assert (
        client.delete(f"/api/v1/annotations/{added_id}", headers={"X-CSRF-Token": csrf}).status_code
        == 204
    )

    # 5. Mark all items reviewed, then mark run reviewed
    assert (
        client.post(
            f"/api/v1/runs/{run_id}/mark-reviewed", headers={"X-CSRF-Token": csrf}
        ).status_code
        == 400
    )
    for it in items:
        rv = client.post(
            f"/api/v1/runs/{run_id}/items/{it['id']}/review",
            headers={"X-CSRF-Token": csrf},
            json={"review_status": "reviewed"},
        )
        assert rv.status_code == 200
    mr = client.post(f"/api/v1/runs/{run_id}/mark-reviewed", headers={"X-CSRF-Token": csrf})
    assert mr.status_code == 200
    assert mr.json()["review_status"] == "reviewed"

    # 6. Request YOLO export, run worker export, download & validate ZIP
    exp_resp = client.post(
        f"/api/v1/runs/{run_id}/exports",
        headers={"X-CSRF-Token": csrf},
        json={"format": "yolo", "scope": "reviewed_only", "include_files": True},
    )
    assert exp_resp.status_code == 202
    exp_id = exp_resp.json()["id"]

    assert process_one_export(session_factory, storage, registry) is True
    dl = client.get(f"/api/v1/exports/{exp_id}/download")
    assert dl.status_code == 200

    zip_file = tmp_path / "downloaded_export.zip"
    zip_file.write_bytes(dl.content)
    with zipfile.ZipFile(zip_file, "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "data.yaml" in names
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["counts"]["exported_items"] == len(items)
        assert any(n.startswith("labels/") and n.endswith(".txt") for n in names)
        assert any(n.startswith("images/") for n in names)

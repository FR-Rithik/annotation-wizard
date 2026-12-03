"""Phase 3 tests: OnnxTextClassifierAdapter, CSV ingestion, formula-safe export, bulk-accept."""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import zipfile
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.adapters.base import (
    AnnotationKind,
    DataType,
    ExportAnnotationRecord,
    ExportRunContext,
    Item,
    ItemWithAnnotations,
)
from app.adapters.default_registry import get_adapter_registry
from app.adapters.onnx_text_classifier import OnnxTextClassifierAdapter
from app.core.config import Settings, get_settings
from app.core.contracts import LabelPayload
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
TEXT_LABELS = {0: "positive", 1: "negative", 2: "neutral"}


def test_text_adapter_validate_ingest_infer_and_export(tmp_path: Path) -> None:
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    onnx_path = model_dir / "model.onnx"
    shutil.copy2(FIXTURES_DIR / "text_classifier_tiny.onnx", onnx_path)
    shutil.copy2(FIXTURES_DIR / "tokenizer.json", model_dir / "tokenizer.json")

    adapter = OnnxTextClassifierAdapter()
    adapter.validate_artifact(onnx_path, TEXT_LABELS, {"max_length": 128})

    csv_path = tmp_path / "reviews.csv"
    csv_path.write_text(
        "id;comment;source\n1;good great product;web\n2;;web\n3;=CMD('calc');email\n",
        encoding="utf-8",
    )

    report = adapter.validate_upload(csv_path, {"text_column": "comment"})
    assert report.is_valid is True
    assert report.accepted_count == 2
    assert report.rejected_count == 1
    assert report.detected_delimiter == ";"
    assert report.detected_columns == ["id", "comment", "source"]

    items = list(adapter.ingest(csv_path, {"text_column": "comment"}))
    assert len(items) == 2
    assert items[0].text_content == "good great product"

    session = adapter.load(onnx_path, TEXT_LABELS, {"max_length": 128})
    item0 = Item(id="0", ordinal=0, data_type=DataType.TEXT, text_content=items[0].text_content)
    prep = adapter.preprocess(item0, session)
    raw = adapter.infer(prep, session)
    cands = adapter.postprocess(raw, item0, session, {})
    assert len(cands) == 1
    assert cands[0].kind == AnnotationKind.LABEL
    parsed = LabelPayload.model_validate(cands[0].payload)
    assert parsed.scores is not None
    assert set(parsed.scores.keys()) == {"positive", "negative", "neutral"}

    # CSV export with formula injection neutralization
    out_dir = tmp_path / "out"
    run_ctx = ExportRunContext(
        run_id="r1",
        dataset_name="reviews",
        model_name="Sentiment",
        model_version="1.0.0",
        artifact_sha256="abc",
        label_map=TEXT_LABELS,
        scope="all",
    )
    export_items = [
        ItemWithAnnotations(
            ordinal=1,
            source_name="row_3",
            review_status="reviewed",
            text_content=items[1].text_content,
            metadata=items[1].metadata,
            annotations=[
                ExportAnnotationRecord(
                    kind=AnnotationKind.LABEL,
                    original=cands[0].payload,
                    current={"label_id": 1, "label": "negative"},
                    status="edited",
                    confidence=0.85,
                )
            ],
        )
    ]
    res = adapter.export("csv", run_ctx, export_items, out_dir)
    assert res.item_count == 1
    rows = list(csv.reader(io.StringIO((out_dir / "annotations.csv").read_text(encoding="utf-8"))))
    assert rows[0] == [
        "id",
        "comment",
        "source",
        "predicted_label",
        "final_label",
        "confidence",
        "review_status",
        "changed",
    ]
    assert rows[1][1] == "'=CMD('calc')"
    assert rows[1][-1] == "true"


@pytest.fixture(scope="module")
def pg_env(tmp_path_factory: pytest.TempPathFactory) -> Generator[Settings, None, None]:
    if TEST_DB_URL is None:
        pytest.skip(
            "Set TEST_DATABASE_URL to a disposable PostgreSQL database for integration tests"
        )
    assert TEST_DB_URL is not None
    data_dir = tmp_path_factory.mktemp("pg_data_p3")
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


def test_phase3_text_e2e_postgres(pg_env: Settings, tmp_path: Path) -> None:
    app = create_app()
    client = TestClient(app)

    r = client.post(
        "/api/v1/auth/register",
        json={
            "email": "textuser@example.com",
            "password": "StrongPassword123!",
            "display_name": "Text User",
        },
    )
    assert r.status_code == 201
    csrf = client.cookies.get("aw_csrf")
    assert csrf

    models = client.get("/api/v1/models").json()
    image_mv = next(m for m in models if m["task_type"] == "image_detection")["versions"][0]["id"]
    text_mv = next(m for m in models if m["task_type"] == "text_classification")["versions"][0][
        "id"
    ]

    csv_bytes = (
        b"ticket_id,feedback\nT1,good great service\nT2,bad terrible delay\nT3,ok normal ride\n"
    )

    up = client.post(
        "/api/v1/datasets",
        headers={"X-CSRF-Token": csrf},
        data={"name": "Feedback CSV", "data_type": "text", "text_column": "feedback"},
        files={"file": ("feedback.csv", csv_bytes, "text/csv")},
    )
    assert up.status_code == 202
    ds_id = up.json()["id"]

    storage = LocalStorageBackend(pg_env.data_dir)
    registry = get_adapter_registry()
    session_factory = get_session_factory()
    assert process_one_dataset(session_factory, storage, registry, pg_env) is True

    # Incompatible model rejected
    bad_run = client.post(
        "/api/v1/runs",
        headers={"X-CSRF-Token": csrf},
        json={"dataset_id": ds_id, "model_version_id": image_mv, "params": {}},
    )
    assert bad_run.status_code == 400

    # Create & execute text run
    run_id = client.post(
        "/api/v1/runs",
        headers={"X-CSRF-Token": csrf},
        json={"dataset_id": ds_id, "model_version_id": text_mv, "params": {}},
    ).json()["id"]
    with session_factory() as db:
        claimed = claim_next_run(db, "p3-worker")
    assert claimed is not None
    execute_run(
        claimed,
        session_factory=session_factory,
        storage=storage,
        registry=registry,
        settings=pg_env,
    )

    # Search filter
    filtered = client.get(f"/api/v1/runs/{run_id}/items?search=terrible").json()["items"]
    assert len(filtered) == 1
    assert "terrible" in filtered[0]["text_content"]

    ann = filtered[0]["annotations"][0]
    # Single-label cannot be deleted
    assert (
        client.delete(
            f"/api/v1/annotations/{ann['id']}", headers={"X-CSRF-Token": csrf}
        ).status_code
        == 400
    )

    # Edit label
    patch = client.patch(
        f"/api/v1/annotations/{ann['id']}",
        headers={"X-CSRF-Token": csrf},
        json={
            "expected_updated_at": ann["updated_at"],
            "current": {"label_id": 1, "label": "negative"},
        },
    )
    assert patch.status_code == 200
    assert patch.json()["current"]["label"] == "negative"

    # Bulk accept
    ba = client.post(
        f"/api/v1/runs/{run_id}/bulk-accept",
        headers={"X-CSRF-Token": csrf},
        json={"min_confidence": 0.1},
    )
    assert ba.status_code == 200
    assert ba.json()["accepted_count"] == 3

    # Export CSV
    exp_id = client.post(
        f"/api/v1/runs/{run_id}/exports",
        headers={"X-CSRF-Token": csrf},
        json={"format": "csv", "scope": "all", "include_files": False},
    ).json()["id"]
    assert process_one_export(session_factory, storage, registry) is True

    dl = client.get(f"/api/v1/exports/{exp_id}/download")
    assert dl.status_code == 200
    zpath = tmp_path / "text_export.zip"
    zpath.write_bytes(dl.content)
    with zipfile.ZipFile(zpath, "r") as zf:
        assert "annotations.csv" in zf.namelist()
        assert "manifest.json" in zf.namelist()
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["counts"]["exported_items"] == 3

"""Phase 6 security, retention, reset, and operations coverage."""

from __future__ import annotations

import io
import os
import stat
import uuid
import zipfile
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.yolo_detection import YoloDetectionAdapter
from app.core.config import Settings, get_settings
from app.core.rate_limit import AuthRateLimiter, RateLimit, account_limit_key
from app.core.security import hash_password
from app.db.models import (
    AuditLog,
    Dataset,
    Export,
    Model,
    ModelVersion,
    PasswordResetToken,
    Run,
    User,
)
from app.db.session import get_engine, get_session_factory
from app.main import create_app
from app.storage.local import LocalStorageBackend
from app.worker.maintenance import purge_expired_data

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(scope="module")
def pg_env(tmp_path_factory: pytest.TempPathFactory) -> Generator[Settings, None, None]:
    if TEST_DB_URL is None:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    os.environ["DATABASE_URL"] = TEST_DB_URL
    os.environ["MIGRATION_DATABASE_URL"] = TEST_DB_URL
    os.environ["DATA_DIR"] = str(tmp_path_factory.mktemp("phase6_data"))
    os.environ["BOOTSTRAP_ADMIN_EMAIL"] = "admin@example.com"
    os.environ["BOOTSTRAP_ADMIN_PASSWORD"] = "AdminPass123!"
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()
    engine = get_engine()
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))

    from alembic import command
    from alembic.config import Config

    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "app" / "db" / "migrations"))
    command.upgrade(alembic_cfg, "head")

    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE TABLE password_reset_tokens, audit_logs, run_events, exports, "
                "annotations, run_items, runs, dataset_items, datasets, model_versions, "
                "models, users RESTART IDENTITY CASCADE"
            )
        )
    from app.core.rate_limit import auth_rate_limiter

    auth_rate_limiter.reset()
    yield get_settings()
    auth_rate_limiter.reset()
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()


def test_auth_rate_limiter_limits_ip_and_hashed_account() -> None:
    limiter = AuthRateLimiter()
    email_key = account_limit_key("login", "Private.User@example.test")
    assert "Private.User@example.test" not in email_key
    limits = [RateLimit("login:ip:127.0.0.1", 3), RateLimit(email_key, 2)]
    assert limiter.check(limits, 60) is None
    assert limiter.check(limits, 60) is None
    assert limiter.check(limits, 60) is not None


def test_production_settings_reject_local_secrets() -> None:
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(environment="production")


def test_production_bootstrap_credentials_are_migration_only() -> None:
    api_settings = Settings(
        environment="production",
        service_role="api",
        secret_key="s" * 48,
        cookie_secure=True,
        app_db_password="a" * 32,
        smtp_host="smtp.example.test",
        smtp_from_email="ops@example.test",
        public_base_url="https://annotation.example.test",
        allowed_origins="https://annotation.example.test",
        bootstrap_admin_email=None,
        bootstrap_admin_password=None,
    )
    assert api_settings.bootstrap_admin_password is None
    with pytest.raises(ValueError, match="Bootstrap admin credentials"):
        Settings(
            environment="production",
            service_role="migration",
            secret_key="s" * 48,
            cookie_secure=True,
            migration_database_url="postgresql+psycopg://postgres:strong-db-secret@db/app",
            app_db_password="a" * 32,
            worker_db_password="w" * 32,
            maintenance_db_password="m" * 32,
            bootstrap_admin_email=None,
            bootstrap_admin_password=None,
        )


def test_maintenance_role_is_read_only(pg_env: Settings) -> None:
    assert TEST_DB_URL is not None
    maintenance_url = make_url(TEST_DB_URL).set(
        username="aw_maintenance",
        password=pg_env.maintenance_db_password,
    )
    engine = create_engine(maintenance_url)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT count(*) FROM audit_logs")).scalar_one()
            mutations = (
                "UPDATE audit_logs SET action = 'changed'",
                "DELETE FROM audit_logs",
                "INSERT INTO audit_logs "
                "(occurred_at, actor_id, actor_role, action, entity_type, entity_id, outcome, "
                "ip_address, user_agent, details) "
                "VALUES (now(), NULL, NULL, 'test', 'test', 'test', 'success', NULL, NULL, '{}')",
            )
            for statement in mutations:
                with pytest.raises(SQLAlchemyError):
                    connection.execute(text(statement))
                connection.rollback()
    finally:
        engine.dispose()


def test_worker_can_purge_password_reset_tokens(pg_env: Settings) -> None:
    assert TEST_DB_URL is not None
    worker_url = make_url(TEST_DB_URL).set(
        username="aw_worker",
        password=pg_env.worker_db_password,
    )
    engine = create_engine(worker_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM password_reset_tokens WHERE expires_at < now()")
            )
    finally:
        engine.dispose()


def test_login_endpoint_returns_canonical_rate_limit_error(pg_env: Settings) -> None:
    from app.core.rate_limit import auth_rate_limiter

    auth_rate_limiter.reset()
    client = TestClient(create_app())
    body = {"email": "rate-limit@example.test", "password": "IncorrectPassword123!"}
    for _ in range(pg_env.auth_rate_limit_account_attempts):
        assert client.post("/api/v1/auth/login", json=body).status_code == 401
    limited = client.post("/api/v1/auth/login", json=body)
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0
    assert limited.json()["error"]["code"] == "rate_limited"


def test_login_ip_limit_uses_forwarded_client_address(pg_env: Settings) -> None:
    from app.core.rate_limit import auth_rate_limiter

    auth_rate_limiter.reset()
    client = TestClient(create_app())
    for index in range(pg_env.auth_rate_limit_ip_attempts):
        response = client.post(
            "/api/v1/auth/login",
            headers={"X-Real-IP": "192.0.2.25"},
            json={
                "email": f"unique-{index}@example.test",
                "password": "IncorrectPassword123!",
            },
        )
        assert response.status_code == 401
    blocked = client.post(
        "/api/v1/auth/login",
        headers={"X-Real-IP": "192.0.2.25"},
        json={"email": "last@example.test", "password": "IncorrectPassword123!"},
    )
    assert blocked.status_code == 429
    independent = client.post(
        "/api/v1/auth/login",
        headers={"X-Real-IP": "198.51.100.25"},
        json={"email": "independent@example.test", "password": "IncorrectPassword123!"},
    )
    assert independent.status_code == 401


def test_zip_member_limit_traversal_symlink_and_compression_ratio(tmp_path: Path) -> None:
    adapter = YoloDetectionAdapter()
    many_members = tmp_path / "many.zip"
    with zipfile.ZipFile(many_members, "w") as archive:
        archive.writestr("one.txt", b"1")
        archive.writestr("two.txt", b"2")
    report = adapter.validate_upload(many_members, {"max_zip_members": 1})
    assert report.is_valid is False
    assert "member limit" in report.issues[0].reason

    image_bytes = io.BytesIO()
    Image.new("RGB", (8, 8), (5, 10, 15)).save(image_bytes, format="PNG")
    traversal_zip = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal_zip, "w") as archive:
        archive.writestr("../../outside.png", image_bytes.getvalue())
    items = list(adapter.ingest(traversal_zip, {}))
    assert len(items) == 1
    assert items[0].source_name == "outside.png"
    assert not (tmp_path.parent / "outside.png").exists()

    symlink_zip = tmp_path / "symlink.zip"
    symlink_info = zipfile.ZipInfo("link.png")
    symlink_info.create_system = 3
    symlink_info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(symlink_zip, "w") as archive:
        archive.writestr(symlink_info, b"target.png")
    symlink_report = adapter.validate_upload(symlink_zip, {})
    assert symlink_report.is_valid is False
    assert "Symbolic links" in symlink_report.issues[0].reason

    ratio_zip = tmp_path / "ratio.zip"
    with zipfile.ZipFile(ratio_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("bomb.jpg", b"A" * 20_000)
    ratio_report = adapter.validate_upload(ratio_zip, {"max_zip_ratio": 10})
    assert ratio_report.is_valid is False
    assert "Compression ratio" in ratio_report.issues[0].reason


def test_password_reset_is_generic_one_time_and_revokes_old_sessions(pg_env: Settings) -> None:
    from app.core.rate_limit import auth_rate_limiter

    auth_rate_limiter.reset()
    session_factory = get_session_factory()
    user_id = uuid.uuid4()
    with session_factory() as db:
        db.add(
            User(
                id=user_id,
                email="reset-user@example.test",
                password_hash=hash_password("InitialPassword123!"),
                display_name="Reset user",
                role="user",
                is_active=True,
            )
        )
        db.commit()

    client = TestClient(create_app())
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "reset-user@example.test", "password": "InitialPassword123!"},
    ).status_code == 200
    known = client.post(
        "/api/v1/auth/password-reset/request", json={"email": "reset-user@example.test"}
    )
    unknown = client.post(
        "/api/v1/auth/password-reset/request", json={"email": "missing@example.test"}
    )
    assert known.status_code == unknown.status_code == 200
    assert known.json()["message"] == unknown.json()["message"]
    reset_token = known.json()["development_token"]
    assert reset_token and reset_token != unknown.json()["development_token"]

    with session_factory() as db:
        token_row = db.scalar(
            select(PasswordResetToken).where(PasswordResetToken.user_id == user_id)
        )
        assert token_row is not None
        assert token_row.token_hash != reset_token

    confirmed = client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": reset_token, "new_password": "ReplacementPassword123!"},
    )
    assert confirmed.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": reset_token, "new_password": "AnotherPassword123!"},
    ).status_code == 400
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "reset-user@example.test", "password": "InitialPassword123!"},
    ).status_code == 401
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "reset-user@example.test", "password": "ReplacementPassword123!"},
    ).status_code == 200

    with session_factory() as db:
        token_row = db.scalar(
            select(PasswordResetToken).where(PasswordResetToken.user_id == user_id)
        )
        assert token_row is not None and token_row.used_at is not None
        assert db.scalar(
            select(AuditLog.id).where(
                AuditLog.actor_id == user_id,
                AuditLog.action == "auth.password_reset",
            )
        ) is not None


def test_owner_can_extend_dataset_expiry(pg_env: Settings) -> None:
    from app.core.rate_limit import auth_rate_limiter

    auth_rate_limiter.reset()
    owner_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    initial_expiry = datetime.now(UTC) + timedelta(days=2)
    with get_session_factory()() as db:
        db.add(
            User(
                id=owner_id,
                email="extend-owner@example.test",
                password_hash=hash_password("ExtendPassword123!"),
                display_name="Extend owner",
                role="user",
                is_active=True,
            )
        )
        db.flush()
        db.add(
            Dataset(
                id=dataset_id,
                owner_id=owner_id,
                name="Extend me",
                data_type="text",
                status="ready",
                source_filename="data.csv",
                item_count=1,
                size_bytes=10,
                expires_at=initial_expiry,
            )
        )
        db.commit()

    client = TestClient(create_app())
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "extend-owner@example.test", "password": "ExtendPassword123!"},
    )
    assert login.status_code == 200
    response = client.patch(
        f"/api/v1/datasets/{dataset_id}",
        headers={"X-CSRF-Token": client.cookies.get("aw_csrf", "")},
        json={"extend_by_days": 30},
    )
    assert response.status_code == 200
    assert datetime.fromisoformat(response.json()["expires_at"]) > initial_expiry + timedelta(
        days=29
    )


def test_retention_expires_exports_and_purges_regular_and_demo_datasets(
    pg_env: Settings,
) -> None:
    now = datetime.now(UTC)
    session_factory = get_session_factory()
    owner_id = uuid.uuid4()
    demo_id = uuid.uuid4()
    model_id = uuid.uuid4()
    version_id = uuid.uuid4()
    expired_dataset_id = uuid.uuid4()
    future_dataset_id = uuid.uuid4()
    demo_dataset_id = uuid.uuid4()
    run_id = uuid.uuid4()
    export_id = uuid.uuid4()
    storage = LocalStorageBackend(pg_env.data_dir)
    expired_dataset_key = f"datasets/{expired_dataset_id}/source/upload.zip"
    demo_dataset_key = f"datasets/{demo_dataset_id}/source/upload.zip"
    export_key = f"exports/{export_id}.zip"
    storage.put_bytes(expired_dataset_key, b"expired dataset")
    storage.put_bytes(demo_dataset_key, b"demo dataset")
    storage.put_bytes(export_key, b"expired export")

    with session_factory() as db:
        db.add_all(
            [
                User(
                    id=owner_id,
                    email="retention-owner@example.test",
                    password_hash=hash_password("RetentionPassword123!"),
                    display_name="Retention owner",
                    role="user",
                    is_active=True,
                    created_at=now,
                ),
                User(
                    id=demo_id,
                    email="retention-demo@example.test",
                    password_hash=hash_password("DemoRetentionPassword123!"),
                    display_name="Retention demo",
                    role="demo",
                    is_active=True,
                    created_at=now - timedelta(hours=pg_env.demo_ttl_hours + 1),
                ),
            ]
        )
        db.flush()
        db.add(
            Model(
                id=model_id,
                slug=f"phase6-{model_id.hex}",
                name="Phase 6 test model",
                description="",
                task_type="image_detection",
                adapter_key="yolo_detection",
                is_active=True,
                created_by=owner_id,
            )
        )
        db.add(
            ModelVersion(
                id=version_id,
                model_id=model_id,
                version="1.0.0",
                artifact_path="models/test/model.onnx",
                artifact_sha256="0" * 64,
                label_map={"0": "test"},
                config={},
                status="active",
                created_by=owner_id,
            )
        )
        db.add_all(
            [
                Dataset(
                    id=expired_dataset_id,
                    owner_id=owner_id,
                    name="Expired",
                    data_type="image",
                    status="ready",
                    source_filename="expired.zip",
                    source_storage_key=expired_dataset_key,
                    item_count=0,
                    size_bytes=15,
                    expires_at=now - timedelta(seconds=1),
                ),
                Dataset(
                    id=future_dataset_id,
                    owner_id=owner_id,
                    name="Kept",
                    data_type="image",
                    status="ready",
                    source_filename="kept.zip",
                    item_count=0,
                    size_bytes=15,
                    expires_at=now + timedelta(days=1),
                ),
                Dataset(
                    id=demo_dataset_id,
                    owner_id=demo_id,
                    name="Expired demo",
                    data_type="image",
                    status="ready",
                    source_filename="demo.zip",
                    source_storage_key=demo_dataset_key,
                    item_count=0,
                    size_bytes=12,
                    created_at=now - timedelta(hours=pg_env.demo_ttl_hours + 1),
                    expires_at=now + timedelta(days=5),
                ),
            ]
        )
        db.flush()
        db.add(
            Run(
                id=run_id,
                owner_id=owner_id,
                dataset_id=future_dataset_id,
                model_version_id=version_id,
                status="completed",
                review_status="not_started",
                params={},
                items_total=0,
                items_done=0,
                items_failed=0,
            )
        )
        db.flush()
        db.add(
            Export(
                id=export_id,
                run_id=run_id,
                requested_by=owner_id,
                format="json",
                scope="all",
                include_files=False,
                status="ready",
                file_path=export_key,
                size_bytes=14,
                created_at=now - timedelta(days=2),
                completed_at=now - timedelta(days=2),
                expires_at=now - timedelta(seconds=1),
            )
        )
        db.commit()

    processed = purge_expired_data(session_factory, storage, pg_env, now=now)
    assert processed >= 4
    with session_factory() as db:
        assert db.get(Dataset, expired_dataset_id) is None
        assert db.get(Dataset, demo_dataset_id) is None
        assert db.get(Dataset, future_dataset_id) is not None
        expired_export = db.get(Export, export_id)
        assert expired_export is not None
        assert expired_export.status == "expired"
        assert expired_export.file_path is None
        assert db.scalar(
            select(AuditLog.id).where(
                AuditLog.action == "dataset.expire",
                AuditLog.entity_id == str(expired_dataset_id),
            )
        ) is not None
    assert not storage.exists(expired_dataset_key)
    assert not storage.exists(demo_dataset_key)
    assert not storage.exists(export_key)


def test_admin_metrics_endpoint_is_admin_only_and_returns_operational_snapshot(
    pg_env: Settings,
) -> None:
    admin_id = uuid.uuid4()
    with get_session_factory()() as db:
        db.add(
            User(
                id=admin_id,
                email="metrics-admin@example.test",
                password_hash=hash_password("MetricsAdminPassword123!"),
                display_name="Metrics admin",
                role="admin",
                is_active=True,
            )
        )
        db.commit()

    client = TestClient(create_app())
    assert client.get("/api/v1/admin/metrics").status_code == 401
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "metrics-admin@example.test", "password": "MetricsAdminPassword123!"},
    )
    assert login.status_code == 200
    response = client.get("/api/v1/admin/metrics")
    assert response.status_code == 200
    payload = response.json()
    assert payload["window_hours"] == 24
    assert "queue_depth" in payload
    assert "inference_ms" in payload
    assert "export_build_ms" in payload

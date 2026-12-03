"""Seed script for initial admin and Road Damage Detector ONNX model (MOD-06)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from app.adapters.base import TaskType
from app.adapters.default_registry import get_adapter_registry
from app.core.config import get_settings
from app.core.contracts import ModelVersionStatus, UserRole
from app.core.security import hash_password
from app.db.models import Model, ModelVersion, User
from app.db.session import get_session_factory
from app.storage.local import LocalStorageBackend

ROAD_DAMAGE_LABELS = {"0": "D00", "1": "D10", "2": "D20", "3": "D40"}
TEXT_SENTIMENT_LABELS = {"0": "positive", "1": "negative", "2": "neutral"}


def seed_initial_data(fixture_onnx: Path | None = None) -> None:
    settings = get_settings()
    storage = LocalStorageBackend(settings.data_dir)
    registry = get_adapter_registry()
    session_factory = get_session_factory()

    onnx_source = fixture_onnx or (
        Path(__file__).resolve().parents[2] / "fixtures" / "road_damage_best.onnx"
    )
    if not onnx_source.is_file():
        raise FileNotFoundError(f"Seed ONNX model not found at {onnx_source}")

    with session_factory() as db:
        admin = db.scalar(select(User).where(User.role == UserRole.ADMIN.value).limit(1))
        if admin is None:
            if not settings.bootstrap_admin_email or not settings.bootstrap_admin_password:
                raise RuntimeError(
                    "Set BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD before seeding"
                )
            admin = User(
                email=settings.bootstrap_admin_email.strip().lower(),
                password_hash=hash_password(settings.bootstrap_admin_password),
                display_name="Platform Admin",
                role=UserRole.ADMIN.value,
                is_active=True,
            )
            db.add(admin)
            db.flush()

        model = db.scalar(select(Model).where(Model.slug == "road-damage-detector"))
        if model is None:
            model = Model(
                slug="road-damage-detector",
                name="Road Damage Detector",
                description="YOLOv8 road damage detector (D00, D10, D20, D40).",
                task_type=TaskType.IMAGE_DETECTION.value,
                adapter_key="yolo_detection",
                is_active=True,
                created_by=admin.id,
            )
            db.add(model)
            db.flush()

        existing_mv = db.scalar(
            select(ModelVersion).where(
                ModelVersion.model_id == model.id, ModelVersion.version == "1.0.0"
            )
        )
        if existing_mv is None:
            raw_bytes = onnx_source.read_bytes()
            sha256 = hashlib.sha256(raw_bytes).hexdigest()
            artifact_key = f"models/{model.id}/1.0.0/model.onnx"
            storage.put_bytes(artifact_key, raw_bytes)

            adapter = registry.get("yolo_detection")
            config = {
                "input_size": 640,
                "conf_threshold": 0.25,
                "iou_threshold": 0.45,
                "max_detections": 300,
                "pad_value": 114,
                "output_layout": "auto",
            }
            adapter.validate_artifact(
                storage.resolve_path(artifact_key),
                {int(k): v for k, v in ROAD_DAMAGE_LABELS.items()},
                config,
            )

            db.add(
                ModelVersion(
                    model_id=model.id,
                    version="1.0.0",
                    artifact_path=artifact_key,
                    artifact_sha256=sha256,
                    label_map=ROAD_DAMAGE_LABELS,
                    config=config,
                    status=ModelVersionStatus.ACTIVE.value,
                    created_by=admin.id,
                    activated_at=datetime.now(UTC),
                )
            )

        # Seed text classification model if tiny fixture is present
        text_onnx = Path(__file__).resolve().parents[2] / "fixtures" / "text_classifier_tiny.onnx"
        text_tok = Path(__file__).resolve().parents[2] / "fixtures" / "tokenizer.json"
        if text_onnx.is_file():
            t_model = db.scalar(select(Model).where(Model.slug == "sentiment-classifier"))
            if t_model is None:
                t_model = Model(
                    slug="sentiment-classifier",
                    name="Sentiment Classifier",
                    description="Single-label text classifier (positive, negative, neutral).",
                    task_type=TaskType.TEXT_CLASSIFICATION.value,
                    adapter_key="onnx_text_classifier",
                    is_active=True,
                    created_by=admin.id,
                )
                db.add(t_model)
                db.flush()

            t_mv = db.scalar(
                select(ModelVersion).where(
                    ModelVersion.model_id == t_model.id, ModelVersion.version == "1.0.0"
                )
            )
            if t_mv is None:
                t_bytes = text_onnx.read_bytes()
                t_sha = hashlib.sha256(t_bytes).hexdigest()
                t_key = f"models/{t_model.id}/1.0.0/model.onnx"
                storage.put_bytes(t_key, t_bytes)
                if text_tok.is_file():
                    storage.put_bytes(
                        f"models/{t_model.id}/1.0.0/tokenizer.json", text_tok.read_bytes()
                    )

                t_adapter = registry.get("onnx_text_classifier")
                t_config = {
                    "max_length": 256,
                    "input_names": ["input_ids"],
                    "low_confidence_threshold": 0.6,
                    "top_k": 1,
                }
                t_adapter.validate_artifact(
                    storage.resolve_path(t_key),
                    {int(k): v for k, v in TEXT_SENTIMENT_LABELS.items()},
                    t_config,
                )
                db.add(
                    ModelVersion(
                        model_id=t_model.id,
                        version="1.0.0",
                        artifact_path=t_key,
                        artifact_sha256=t_sha,
                        label_map=TEXT_SENTIMENT_LABELS,
                        config=t_config,
                        status=ModelVersionStatus.ACTIVE.value,
                        created_by=admin.id,
                        activated_at=datetime.now(UTC),
                    )
                )
        db.commit()


if __name__ == "__main__":
    seed_initial_data()

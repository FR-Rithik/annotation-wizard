"""Worker tasks for dataset ingestion, run execution, and stall recovery (SPEC.md §6.5)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from sqlalchemy import CursorResult, or_, select, text
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.adapters.base import (
    AdapterError,
    AnnotationKind,
    DataType,
    ExportAnnotationRecord,
    ExportRunContext,
    Item,
    ItemError,
    ItemWithAnnotations,
)
from app.adapters.registry import AdapterRegistry
from app.core.config import Settings
from app.core.contracts import DatasetStatus, ExportStatus, RunItemStatus, RunStatus
from app.core.logging import get_logger
from app.db.models import (
    Annotation,
    Dataset,
    DatasetItem,
    Export,
    Model,
    ModelVersion,
    Run,
    RunEvent,
    RunItem,
)
from app.storage.base import StorageBackend

logger = get_logger(__name__)

DATA_TYPE_DEFAULT_ADAPTER = {
    DataType.IMAGE.value: "yolo_detection",
    DataType.TEXT.value: "onnx_text_classifier",
}


def _sha256_file(path: Any) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def process_one_dataset(
    session_factory: sessionmaker[Session],
    storage: StorageBackend,
    registry: AdapterRegistry,
    settings: Settings,
) -> bool:
    """Ingest one dataset in 'validating' status. Returns True if work was done."""
    with session_factory() as db:
        ds = db.scalar(
            select(Dataset)
            .where(Dataset.status == DatasetStatus.VALIDATING.value)
            .order_by(Dataset.created_at.asc())
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if ds is None:
            return False
        ds_id = ds.id
        data_type = ds.data_type
        source_key = ds.source_storage_key
        text_column = ds.text_column

        if not source_key:
            ds.status = DatasetStatus.INVALID.value
            ds.validation_report = {"is_valid": False, "issues": [{"reason": "Missing upload"}]}
            db.commit()
            return True

        adapter_key = DATA_TYPE_DEFAULT_ADAPTER[data_type]
        adapter = registry.get(adapter_key)
        source_path = storage.resolve_path(source_key)
        from app.db.models import User

        owner = db.get(User, ds.owner_id)
        is_demo = owner is not None and owner.role == "demo"
        options: dict[str, Any] = {
            "max_images": settings.demo_max_images if is_demo else settings.max_images,
            "max_upload_mb": settings.max_upload_mb,
            "max_zip_members": settings.max_zip_members,
            "max_image_mb": settings.max_image_mb,
            "max_image_pixels": settings.max_image_pixels,
            "max_zip_ratio": settings.max_zip_ratio,
            "max_rows": settings.demo_max_rows if is_demo else settings.max_rows,
            "max_text_chars": settings.max_text_chars,
            "text_column": text_column,
        }

        report = adapter.validate_upload(source_path, options)
        report_dict = {
            "is_valid": report.is_valid,
            "accepted_count": report.accepted_count,
            "rejected_count": report.rejected_count,
            "issues": [asdict(i) for i in report.issues],
            "detected_columns": report.detected_columns,
            "detected_delimiter": report.detected_delimiter,
            "summary": report.summary,
        }
        if not report.is_valid:
            ds.status = DatasetStatus.INVALID.value
            ds.validation_report = report_dict
            ds.item_count = 0
            db.commit()
            return True

        ingested_count = 0
        for new_item in adapter.ingest(source_path, options):
            item_key: str | None = None
            thumb_key: str | None = None
            if new_item.content_bytes is not None:
                ext = new_item.content_ext or "bin"
                item_key = f"datasets/{ds_id}/items/{new_item.ordinal}.{ext}"
                storage.put_bytes(item_key, new_item.content_bytes)
            if new_item.thumbnail_bytes is not None:
                thumb_key = f"datasets/{ds_id}/thumbs/{new_item.ordinal}.webp"
                storage.put_bytes(thumb_key, new_item.thumbnail_bytes)

            db.add(
                DatasetItem(
                    dataset_id=ds_id,
                    ordinal=new_item.ordinal,
                    storage_key=item_key,
                    thumb_storage_key=thumb_key,
                    text_content=new_item.text_content,
                    item_metadata=new_item.metadata,
                    sha256=new_item.sha256,
                )
            )
            ingested_count += 1

        ds.item_count = ingested_count
        ds.validation_report = report_dict
        ds.status = DatasetStatus.READY.value if ingested_count > 0 else DatasetStatus.INVALID.value
        db.commit()
        logger.info("Ingested dataset %s (%d items, status=%s)", ds_id, ingested_count, ds.status)
        return True


def claim_next_run(db: Session, worker_id: str) -> uuid.UUID | None:
    """Atomically claim one queued run using FOR UPDATE SKIP LOCKED."""
    row = db.execute(
        text(
            """
            UPDATE runs
            SET status = 'running',
                claimed_by = :worker_id,
                started_at = COALESCE(started_at, now()),
                heartbeat_at = now()
            WHERE id = (
                SELECT id FROM runs
                WHERE status = 'queued'
                ORDER BY queued_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            RETURNING id
            """
        ),
        {"worker_id": worker_id},
    ).first()
    if row is None:
        return None
    db.commit()
    return uuid.UUID(str(row[0]))


def recover_stalled_runs(db: Session, stall_seconds: int) -> int:
    """Requeue running runs whose heartbeat has expired."""
    cutoff = datetime.now(UTC) - timedelta(seconds=stall_seconds)
    result = db.execute(
        text(
            """
            UPDATE runs
            SET status = 'queued',
                claimed_by = NULL
            WHERE status = 'running'
              AND heartbeat_at < :cutoff
            """
        ),
        {"cutoff": cutoff},
    )
    db.commit()
    return int(cast(CursorResult[Any], result).rowcount or 0)


def execute_run(
    run_id: uuid.UUID,
    *,
    session_factory: sessionmaker[Session],
    storage: StorageBackend,
    registry: AdapterRegistry,
    settings: Settings,
    stop_requested: Callable[[], bool] | None = None,
) -> None:
    """Execute one claimed run item-by-item."""
    with session_factory() as db:
        run = db.get(Run, run_id)
        if run is None:
            return
        mv = db.get(ModelVersion, run.model_version_id)
        if mv is None:
            run.status = RunStatus.FAILED.value
            run.error_summary = "Model version not found"
            run.finished_at = datetime.now(UTC)
            db.commit()
            return
        model = db.get(Model, mv.model_id)
        if model is None:
            run.status = RunStatus.FAILED.value
            run.error_summary = "Model not found"
            run.finished_at = datetime.now(UTC)
            db.commit()
            return

        adapter = registry.get(model.adapter_key)
        artifact_path = storage.resolve_path(mv.artifact_path)
        run_params = dict(run.params or {})
        label_map = {int(k): str(v) for k, v in mv.label_map.items()}
        config = dict(mv.config or {})

        db.add(
            RunEvent(
                run_id=run.id,
                event_type="started",
                message=f"Run started with {model.name} v{mv.version}.",
                payload={"model": model.slug, "version": mv.version},
                created_at=datetime.now(UTC),
            )
        )
        db.commit()

        try:
            if not artifact_path.is_file():
                raise AdapterError("Model artifact file missing on storage")
            actual_sha = _sha256_file(artifact_path)
            if actual_sha != mv.artifact_sha256:
                raise AdapterError("Model artifact SHA-256 checksum mismatch")
            model_session = adapter.load(artifact_path, label_map, config)
        except AdapterError as exc:
            run.status = RunStatus.FAILED.value
            run.error_summary = str(exc)
            run.finished_at = datetime.now(UTC)
            db.add(
                RunEvent(
                    run_id=run.id,
                    event_type="failed",
                    message=f"Run failed: {exc}",
                    payload={},
                    created_at=datetime.now(UTC),
                )
            )
            db.commit()
            return

        pending_ids = list(
            db.scalars(
                select(RunItem.id)
                .join(DatasetItem, RunItem.dataset_item_id == DatasetItem.id)
                .where(RunItem.run_id == run.id, RunItem.status == RunItemStatus.PENDING.value)
                .order_by(DatasetItem.ordinal.asc())
            ).all()
        )

    last_hb = time.monotonic()
    for ri_id in pending_ids:
        if stop_requested is not None and stop_requested():
            with session_factory() as db:
                r = db.get(Run, run_id)
                if r and r.status == RunStatus.RUNNING.value:
                    r.status = RunStatus.QUEUED.value
                    r.claimed_by = None
                    db.commit()
            return

        with session_factory() as db:
            r = db.get(Run, run_id)
            if r is None or r.status == RunStatus.CANCELLED.value:
                return

            now_mono = time.monotonic()
            if now_mono - last_hb >= settings.heartbeat_seconds:
                r.heartbeat_at = datetime.now(UTC)
                last_hb = now_mono

            ri = db.get(RunItem, ri_id)
            if ri is None or ri.status != RunItemStatus.PENDING.value:
                continue
            ds_item = db.get(DatasetItem, ri.dataset_item_id)
            if ds_item is None:
                continue

            item = Item(
                id=str(ds_item.id),
                ordinal=ds_item.ordinal,
                data_type=DataType(adapter.data_type),
                file_path=storage.resolve_path(ds_item.storage_key)
                if ds_item.storage_key
                else None,
                text_content=ds_item.text_content,
                metadata=ds_item.item_metadata,
            )

            t0 = time.perf_counter()
            try:
                prep = adapter.preprocess(item, model_session)
                raw = adapter.infer(prep, model_session)
                candidates = adapter.postprocess(raw, item, model_session, run_params)
                elapsed_ms = int((time.perf_counter() - t0) * 1000)

                now_utc = datetime.now(UTC)
                for cand in candidates:
                    db.add(
                        Annotation(
                            run_item_id=ri.id,
                            kind=cand.kind.value,
                            original=cand.payload,
                            current=cand.payload,
                            status="unchanged",
                            confidence=cand.confidence,
                            schema_version=cand.schema_version,
                            updated_at=now_utc,
                        )
                    )
                ri.status = RunItemStatus.SUCCEEDED.value
                ri.inference_ms = elapsed_ms
                r.items_done += 1
                db.commit()
            except ItemError as exc:
                db.rollback()
                with session_factory() as err_db:
                    err_ri = err_db.get(RunItem, ri_id)
                    err_r = err_db.get(Run, run_id)
                    if err_ri and err_r:
                        err_ri.status = RunItemStatus.FAILED.value
                        err_ri.error_message = str(exc)
                        err_r.items_done += 1
                        err_r.items_failed += 1
                        err_db.add(
                            RunEvent(
                                run_id=run_id,
                                event_type="item_failed",
                                message=f"Item {item.ordinal} failed: {exc}",
                                payload={"ordinal": item.ordinal},
                                created_at=datetime.now(UTC),
                            )
                        )
                        err_db.commit()
            except AdapterError as exc:
                db.rollback()
                with session_factory() as fail_db:
                    fail_r = fail_db.get(Run, run_id)
                    if fail_r:
                        fail_r.status = RunStatus.FAILED.value
                        fail_r.error_summary = str(exc)
                        fail_r.finished_at = datetime.now(UTC)
                        fail_db.add(
                            RunEvent(
                                run_id=run_id,
                                event_type="failed",
                                message=f"Run aborted due to adapter error: {exc}",
                                payload={},
                                created_at=datetime.now(UTC),
                            )
                        )
                        fail_db.commit()
                return

    with session_factory() as db:
        r = db.get(Run, run_id)
        if r is None or r.status in {RunStatus.CANCELLED.value, RunStatus.FAILED.value}:
            return
        if r.items_failed == 0:
            r.status = RunStatus.COMPLETED.value
            ev_type = "completed"
            msg = f"Completed all {r.items_total} item(s)."
        elif r.items_failed < r.items_total:
            r.status = RunStatus.COMPLETED_WITH_ERRORS.value
            ev_type = "completed_with_errors"
            msg = f"Completed with {r.items_failed} failed item(s) out of {r.items_total}."
        else:
            r.status = RunStatus.FAILED.value
            r.error_summary = "All items failed"
            ev_type = "failed"
            msg = "All items failed."
        r.finished_at = datetime.now(UTC)
        db.add(
            RunEvent(
                run_id=r.id,
                event_type=ev_type,
                message=msg,
                payload={"items_done": r.items_done, "items_failed": r.items_failed},
                created_at=datetime.now(UTC),
            )
        )
        db.commit()


def process_one_export(
    session_factory: sessionmaker[Session],
    storage: StorageBackend,
    registry: AdapterRegistry,
) -> bool:
    """Claim and build one queued export ZIP with manifest.json. Returns True if work was done."""
    with session_factory() as db:
        exp = db.scalar(
            select(Export)
            .where(
                Export.status == ExportStatus.QUEUED.value,
                or_(Export.expires_at.is_(None), Export.expires_at > datetime.now(UTC)),
            )
            .order_by(Export.created_at.asc())
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if exp is None:
            return False
        exp.status = ExportStatus.RUNNING.value
        db.commit()
        export_id = exp.id

    with session_factory() as db:
        exp = db.get(Export, export_id)
        if exp is None:
            return True
        run = db.get(Run, exp.run_id)
        if run is None:
            exp.status = ExportStatus.FAILED.value
            exp.error_message = "Run not found"
            exp.completed_at = datetime.now(UTC)
            db.commit()
            return True
        ds = db.get(Dataset, run.dataset_id)
        mv = db.get(ModelVersion, run.model_version_id)
        if ds is None or mv is None:
            exp.status = ExportStatus.FAILED.value
            exp.error_message = "Dataset or model version missing"
            exp.completed_at = datetime.now(UTC)
            db.commit()
            return True
        model = db.get(Model, mv.model_id)
        assert model is not None
        adapter = registry.get(model.adapter_key)

        all_run_items = list(
            db.scalars(
                select(RunItem)
                .join(DatasetItem, RunItem.dataset_item_id == DatasetItem.id)
                .where(RunItem.run_id == run.id)
                .options(selectinload(RunItem.dataset_item), selectinload(RunItem.annotations))
                .order_by(DatasetItem.ordinal.asc())
            ).all()
        )

        failed_count = sum(1 for ri in all_run_items if ri.status == RunItemStatus.FAILED.value)
        succeeded_items = [ri for ri in all_run_items if ri.status == RunItemStatus.SUCCEEDED.value]
        if exp.scope == "reviewed_only":
            selected = [ri for ri in succeeded_items if ri.review_status == "reviewed"]
            skipped_unreviewed = len(succeeded_items) - len(selected)
        else:
            selected = succeeded_items
            skipped_unreviewed = 0

        export_items = [
            ItemWithAnnotations(
                ordinal=ri.dataset_item.ordinal,
                source_name=str(
                    ri.dataset_item.item_metadata.get(
                        "original_filename", f"item_{ri.dataset_item.ordinal}"
                    )
                ),
                review_status=ri.review_status,
                file_path=storage.resolve_path(ri.dataset_item.storage_key)
                if ri.dataset_item.storage_key
                else None,
                text_content=ri.dataset_item.text_content,
                metadata=ri.dataset_item.item_metadata,
                annotations=[
                    ExportAnnotationRecord(
                        kind=AnnotationKind(ann.kind),
                        original=ann.original,
                        current=ann.current,
                        status=ann.status,
                        confidence=float(ann.confidence) if ann.confidence is not None else None,
                    )
                    for ann in ri.annotations
                ],
            )
            for ri in selected
        ]

        run_ctx = ExportRunContext(
            run_id=str(run.id),
            dataset_name=ds.name,
            model_name=model.name,
            model_version=mv.version,
            artifact_sha256=mv.artifact_sha256,
            label_map={int(k): str(v) for k, v in mv.label_map.items()},
            scope=exp.scope,
            include_files=exp.include_files,
        )

        try:
            with tempfile.TemporaryDirectory() as tmp_str:
                tmp_dir = Path(tmp_str)
                build_dir = tmp_dir / "bundle"
                result = adapter.export(exp.format, run_ctx, export_items, build_dir)

                manifest = {
                    "export_id": str(exp.id),
                    "created_at": datetime.now(UTC).isoformat(),
                    "run_id": str(run.id),
                    "dataset": {"name": ds.name, "item_count": ds.item_count},
                    "model": {
                        "name": model.name,
                        "version": mv.version,
                        "artifact_sha256": mv.artifact_sha256,
                    },
                    "scope": exp.scope,
                    "format": exp.format,
                    "labels": mv.label_map,
                    "counts": {
                        "exported_items": result.item_count,
                        "failed_items": failed_count,
                        "skipped_unreviewed": skipped_unreviewed,
                    },
                }
                (build_dir / "manifest.json").write_text(
                    json.dumps(manifest, indent=2), encoding="utf-8"
                )

                zip_local = tmp_dir / f"{exp.id}.zip"
                with zipfile.ZipFile(zip_local, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for file_path in sorted(build_dir.rglob("*")):
                        if file_path.is_file():
                            zf.write(file_path, arcname=file_path.relative_to(build_dir).as_posix())

                zip_bytes = zip_local.read_bytes()
                export_key = f"exports/{exp.id}.zip"
                storage.put_bytes(export_key, zip_bytes)

                exp.status = ExportStatus.READY.value
                exp.completed_at = datetime.now(UTC)
                exp.file_path = export_key
                exp.file_sha256 = hashlib.sha256(zip_bytes).hexdigest()
                exp.size_bytes = len(zip_bytes)
                exp.item_count = result.item_count
                db.add(
                    RunEvent(
                        run_id=run.id,
                        event_type="export_ready",
                        message=f"Export ready ({exp.format}, {result.item_count} items).",
                        payload={"export_id": str(exp.id), "format": exp.format},
                        created_at=datetime.now(UTC),
                    )
                )
                db.commit()
        except Exception:
            exp.status = ExportStatus.FAILED.value
            exp.error_message = "Export generation failed; check operator logs using the export ID."
            exp.completed_at = datetime.now(UTC)
            db.commit()
            logger.error("Export %s failed", exp.id)

        return True

"""Background worker main loop (SPEC.md §6.5)."""

from __future__ import annotations

import os
import signal
import time

from app.adapters.default_registry import get_adapter_registry
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_session_factory
from app.storage.local import LocalStorageBackend
from app.worker.maintenance import purge_expired_data
from app.worker.processor import (
    claim_next_run,
    execute_run,
    process_one_dataset,
    process_one_export,
    recover_stalled_runs,
)

logger = get_logger(__name__)


def run_worker_loop() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    storage = LocalStorageBackend(settings.data_dir)
    registry = get_adapter_registry()
    session_factory = get_session_factory(settings.worker_database_url)
    worker_id = f"worker-{os.getpid()}"

    stopping = False

    def _handle_sig(_signum: int, _frame: object) -> None:
        nonlocal stopping
        logger.info("Shutdown signal received; finishing current item")
        stopping = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    last_recovery = 0.0
    last_maintenance = 0.0
    logger.info("Worker %s started", worker_id)

    while not stopping:
        did_work = False

        now = time.monotonic()
        if now - last_recovery >= max(10, settings.stall_seconds // 2):
            with session_factory() as db:
                recovered = recover_stalled_runs(db, settings.stall_seconds)
                if recovered:
                    logger.warning("Recovered %d stalled run(s)", recovered)
            last_recovery = now

        if now - last_maintenance >= settings.maintenance_interval_seconds:
            purged = purge_expired_data(session_factory, storage, settings)
            if purged:
                logger.info("Retention maintenance processed %d record(s)", purged)
            last_maintenance = now

        if process_one_dataset(session_factory, storage, registry, settings):
            did_work = True

        if process_one_export(session_factory, storage, registry):
            did_work = True

        with session_factory() as db:
            run_id = claim_next_run(db, worker_id)
        if run_id is not None:
            did_work = True
            execute_run(
                run_id,
                session_factory=session_factory,
                storage=storage,
                registry=registry,
                settings=settings,
                stop_requested=lambda: stopping,
            )

        if not did_work:
            time.sleep(settings.worker_poll_seconds)


if __name__ == "__main__":
    run_worker_loop()

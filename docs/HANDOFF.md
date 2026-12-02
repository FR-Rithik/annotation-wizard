# Agent Handoff & Project State

**Last updated:** 2026-12-02  
**Current status:** Phases 0, 1, 2, 3, and 4 are **complete and verified**. Next up is **Phase 5 — History and audit**.

Read [AGENTS.md](../AGENTS.md), [SPEC.md](SPEC.md), [diagrams.md](diagrams.md), and [DECISIONS.md](DECISIONS.md) before making changes. Follow the phase-gate rule strictly: finish Phase 5 and verify its gate before starting Phase 6.

---

## 1. Completed Phases

| Phase | Status | Gate Proven By |
|---|---|---|
| **Phase 0 — Contracts** | Done | `ruff`, `mypy`, `pytest tests/test_phase0_contracts.py` (4 passed) |
| **Phase 1 — Foundation & `yolo_detection`** | Done | `ruff`, `mypy`, `pytest` (9 unit/contract passed + `test_phase1_e2e_postgres.py` passed against Postgres 16), `frontend` `npm run build` passed |
| **Phase 2 — Image review & export** | Done | `ruff`, `mypy`, `test_phase2_review_and_export.py` passed against Postgres 16, `frontend` `npm run build` passed |
| **Phase 3 — Text adapter (`onnx_text_classifier`)** | Done | `ruff`, `mypy` (46 files), `test_phase3_text.py` passed, `frontend` `npm run build` passed |
| **Phase 4 — Roles & model registry** | Done | `ruff`, `mypy` (48 files), `test_phase4_admin_and_roles.py` (access matrix, pickle rejection, smoke test, immutability, demo quota, admin register + user run) passed, `frontend` `npm run build` passed |
| **Phase 5 — History & audit** | **Next** | — |
| Phase 6 — Hardening & operations | Pending | — |

---

## 2. Environment & Verification Commands

### Backend (`backend/`)
- **Python:** 3.12 virtualenv at `backend/.venv` (managed with `uv`).
- **Pytest temp dir:** `backend/pyproject.toml` sets `addopts = "--basetemp=.pytest-tmp"` so temp directories stay inside the workspace.
- **Run lint, type-check, and unit tests:**
  ```powershell
  cd "d:\Software_project_from_github\Annotation Wizard v2\backend"
  .venv\Scripts\ruff.exe check app tests
  .venv\Scripts\mypy.exe app tests
  .venv\Scripts\pytest.exe -v
  ```
- **PostgreSQL 16 for E2E / service tests:**
  - Port `5432` was already allocated on this machine, so `docker-compose.yml` maps `${POSTGRES_HOST_PORT:-5433}:5432`.
  - Start DB: `docker compose up -d db`
  - Test URL: `postgresql+psycopg://postgres:postgres@localhost:5433/annotation_wizard`
  - Run DB E2E test: `.venv\Scripts\pytest.exe tests/test_phase1_e2e_postgres.py -v`

### Frontend (`frontend/`)
- **Node:** v18.17.0 / npm 9.8.1.
- **Dev & build:**
  ```powershell
  cd "d:\Software_project_from_github\Annotation Wizard v2\frontend"
  npm run build   # runs tsc -b && vite build
  ```

### Full Stack (`docker-compose.yml`)
- Services: `db` (Postgres 16 on host port `5433`), `api` (runs `alembic upgrade head`, `python -m app.db.seed`, and `uvicorn` on `8000`), `worker` (`python -m app.worker.main`), `web` (Nginx on `8080`).

---

## 3. Repository Map (What Exists Now)

```text
backend/
  alembic.ini
  pyproject.toml                          # ruff (ignores B008), mypy strict (ignores onnxruntime.*), pytest
  fixtures/
    road_damage_best.onnx                 # copied from D:\Software_project_from_github\road-damage-api-main\best.onnx
    sample_dataset.zip                    # copied from road-damage-api-main/app/static/sample_dataset.zip
    text_classifier_tiny.onnx             # tiny ONNX text classifier fixture
    tokenizer.json                        # vocab fixture for tiny text classifier
  app/
    main.py                               # FastAPI app, CORS, X-Request-Id, exception handlers, bootstrap admin
    adapters/
      base.py                             # Adapter Protocol, TaskType, DataType, AnnotationKind, ItemError, AdapterError
      registry.py                         # AdapterRegistry
      default_registry.py                 # Registers YoloDetectionAdapter + OnnxTextClassifierAdapter
      yolo_detection/adapter.py           # ZIP validation, Pillow/EXIF, .webp thumbs, letterbox, ONNX, NMS, YOLO/COCO/JSON export
      onnx_text_classifier/adapter.py     # CSV validation/ingest, ONNX inference, softmax, formula-safe CSV & JSON export
    api/
      deps.py                             # get_storage, get_current_user (sliding JWT, CSRF), require_admin
      routers/
        auth.py                           # /auth/register, /login, /logout, /me
        models.py                         # /models, /models/{id}
        datasets.py                       # /datasets (202 upload), list/get/patch/delete, items, /file, /thumb
        runs.py                           # /runs (202 create w/ Idempotency-Key & demo quota), cancel, retry-failed, items
        review.py                         # add/patch/delete/reset annotations, item/run review, bulk-accept, /runs/{id}/stats
        exports.py                        # /runs/{id}/exports, /exports/{id}, /exports/{id}/download
        admin.py                          # /admin/adapters, models, versions (activate/retire/immutability), users, runs, stats
        ops.py                            # /health, /ready
    core/
      config.py                           # Settings (env vars + demo quotas)
      contracts.py                        # Enums, run state machine, BBoxPayload, LabelPayload, ErrorResponse, CursorPage
      errors.py                           # AppError + canonical {"error": {"code", "message", "details", "request_id"}}
      logging.py                          # JSON formatter with request_id & user_id contextvars
      security.py                         # Argon2id (min 10 chars), HS256 JWT (30m idle / 8h max), CSRF token
    db/
      session.py                          # get_engine, get_session_factory, get_db
      models.py                           # All 11 ORM models (users..audit_logs, JSONB(none_as_null=True) on annotations)
      seed.py                             # Seeds Platform Admin + Road Damage Detector v1.0.0 + Sentiment Classifier v1.0.0
      migrations/versions/
        0001_initial_schema.py
        0002_annotation_immutability_trigger.py
    services/
      review.py                           # Annotation lifecycle, 409 conflict detection, bulk-accept, single-label delete guard
    storage/
      base.py                             # StorageBackend Protocol & validate_storage_key
      local.py                            # LocalStorageBackend (atomic tmp+replace writes)
    worker/
      processor.py                        # process_one_dataset, process_one_export, claim_next_run, recover_stalled_runs, execute_run
      main.py                             # Polling loop + SIGINT/SIGTERM graceful shutdown
  tests/
    test_phase0_contracts.py
    test_phase1_yolo.py
    test_phase1_e2e_postgres.py
    test_phase2_review_and_export.py
    test_phase3_text.py
    test_phase4_admin_and_roles.py

frontend/
  src/
    api/client.ts                         # Cookie + X-CSRF-Token fetch wrapper (user, review, export, admin endpoints)
    components/
      BoxEditor.tsx                       # Interactive canvas bbox editor + keyboard shortcuts + autosave
      LabelTable.tsx                      # Text classification review table + bulk accept + keyboard shortcuts
      AdminConsole.tsx                    # Admin models/versions/users/runs/stats console
      PredictionViewer.tsx                # Phase 1 read-only bbox viewer
    App.tsx                               # Auth, Workspace (Image & Text upload/run/review/export), Admin switcher
```

---

## 4. Important Notes & Conventions Discovered

1. **External reference repo:** `D:\Software_project_from_github\road-damage-api-main` was used **only** for `best.onnx`, `CLASS_NAMES = {0: "D00", 1: "D10", 2: "D20", 3: "D40"}`, dual YOLOv8 output decoding (`Nx6` embedded NMS + raw YOLOv8), and `sample_dataset.zip`. Do not copy its routes or static UI.
2. **Import locations:** `TaskType`, `DataType`, and `AnnotationKind` are in `app.adapters.base`; `RunStatus`, `DatasetStatus`, `AnnotationStatus`, etc. are in `app.core.contracts`.
3. **Alembic:** `alembic.ini` requires `qualname` on `[logger_sqlalchemy]` and `[logger_alembic]` (already fixed).

4. **SQLAlchemy `JSONB` `None` vs SQL `NULL`:** `Annotation.original` and `Annotation.current` use `JSONB(none_as_null=True)` so Python `None` binds as SQL `NULL` (required for `ck_annotations_added_original_null` and `ck_annotations_deleted_current_null`).

---

## 5. Next Step: Phase 5 — History & Audit

**Requirements:** `AUD-01`..`AUD-04`, `JOB-09`.  
**Gate:** Audit entries cannot be changed through the application database role.

### Phase 5 Implementation Checklist
1. **Database Roles & Append-Only Audit (`0003_audit_append_only_roles.py`):**
   - Create `aw_app` / `aw_worker` roles with `INSERT` and `SELECT` only on `audit_logs` (no `UPDATE` or `DELETE`), plus a defensive `BEFORE UPDATE OR DELETE` trigger on `audit_logs`.
2. **Audit Service (`backend/app/services/audit.py`):**
   - Emit `audit_logs` for `auth.*`, `user.*`, `model.*`, `model_version.*`, `dataset.*`, `run.*`, `review.saved` (summarized, max 1 per run per 5-minute window), `export.*`, `access.denied`, `admin.view_user_data`.
3. **Endpoints (`GET /runs/{id}/events`, `GET /admin/audit-logs`):**
   - Filterable by `actor_id`, `action`, `entity_type`, `entity_id`, `from`, `to` with cursor pagination.
4. **Frontend:**
   - Run timeline view (`run_events`) on run workspace and filterable Audit Log tab in `AdminConsole`.
5. **Tests:** Verify `UPDATE`/`DELETE` on `audit_logs` fails under the app DB role, verify `review.saved` throttling, and verify `admin.view_user_data`.

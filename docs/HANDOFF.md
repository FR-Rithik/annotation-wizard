# Agent Handoff & Project State

**Last updated:** 2026-12-02  
**Current status:** Phases 0 through 6 are complete and verified. Phase 7 is deferred until selected by the owner.

Read the project instructions and specification before changes. Phase 6's security and restore gates are verified. Do not start Phase 7 until the owner selects it.

---

## 1. Completed Phases

| Phase | Status | Gate Proven By |
|---|---|---|
| **Phase 0 — Contracts** | Done | `ruff`, `mypy`, `pytest tests/test_phase0_contracts.py` (4 passed) |
| **Phase 1 — Foundation & `yolo_detection`** | Done | `ruff`, `mypy`, `pytest` (9 unit/contract passed + `test_phase1_e2e_postgres.py` passed against Postgres 16), `frontend` `npm run build` passed |
| **Phase 2 — Image review & export** | Done | `ruff`, `mypy`, `test_phase2_review_and_export.py` passed against Postgres 16, `frontend` `npm run build` passed |
| **Phase 3 — Text adapter (`onnx_text_classifier`)** | Done | `ruff`, `mypy` (46 files), `test_phase3_text.py` passed, `frontend` `npm run build` passed |
| **Phase 4 — Roles & model registry** | Done | `ruff`, `mypy` (48 files), `test_phase4_admin_and_roles.py` (access matrix, pickle rejection, smoke test, immutability, demo quota, admin register + user run) passed, `frontend` `npm run build` passed |
| **Phase 5 — History & audit** | Done | Ruff, mypy, full pytest (24 passed against a disposable PostgreSQL database), frontend TypeScript check and Vite production build |
| **Phase 6 — Hardening & operations** | Done | Ruff, mypy (59 files), full pytest (36 passed against disposable PostgreSQL 16), frontend TypeScript + Vite production build, Compose config parsed; PostgreSQL 16 dump/restore and storage extraction verified |

---

## 2. Environment & Verification Commands

### Backend (`backend/`)
- **Python:** 3.12 virtualenv at `backend/.venv` (managed with `uv`).
- **Pytest temp dir:** Integration fixtures require TEST_DATABASE_URL and truncate that database; always point it to a disposable PostgreSQL database. Use --basetemp under the system temp directory if the repository pytest cache is read-only.
- **Run lint, type-check, and unit tests:**
  ```powershell
  cd "d:\Software_project_from_github\Annotation Wizard v2\backend"
  .venv\Scripts\ruff.exe check app tests
  .venv\Scripts\mypy.exe app tests
  $env:TEST_DATABASE_URL = "postgresql+psycopg://<test-admin>:<password>@localhost:5433/annotation_wizard_test"
  .venv\Scripts\pytest.exe -v
  ```
- **PostgreSQL 16 for E2E / service tests:**
  - Port `5432` was already allocated on this machine, so `docker-compose.yml` maps `${POSTGRES_HOST_PORT:-5433}:5432`.
  - Start DB: `docker compose up -d db`
  - Set `TEST_DATABASE_URL` to a disposable database on that PostgreSQL instance before integration tests; never use the application database because test fixtures truncate it.
  - Run DB tests: `.venv\Scripts\pytest.exe -v`

### Frontend (`frontend/`)
- **Node:** v18.17.0 / npm 9.8.1.
- **Dev & build:**
  ```powershell
  cd "d:\Software_project_from_github\Annotation Wizard v2\frontend"
  npm run build   # runs tsc -b && vite build
  ```

### Full Stack (`docker-compose.yml`)
- Services: db (Postgres 16 on host port 5433), one-shot migrate (Alembic, role rotation and seed), api (Uvicorn on 8000), worker (inference and retention), web (Nginx on 8080), and optional backup (ops profile). Docker Compose execution requires a running daemon.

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
    main.py                               # FastAPI app, CORS, X-Request-Id, exception handlers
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
      config.py                           # Settings, production validation, retention and security limits
      contracts.py                        # Enums, run state machine, BBoxPayload, LabelPayload, ErrorResponse, CursorPage
      pagination.py                       # Opaque keyset cursors for append-only feeds
      errors.py                           # AppError + canonical {"error": {"code", "message", "details", "request_id"}}
      logging.py                          # JSON formatter with request_id & user_id contextvars
      security.py                         # Argon2id (min 10 chars), HS256 JWT (30m idle / 8h max), CSRF token
    db/
      session.py                          # get_engine, get_session_factory, get_db
      models.py                           # All 11 ORM models (users..audit_logs, JSONB(none_as_null=True) on annotations)
      seed.py                             # Migration service seeds first admin and bundled ONNX models
      migrations/versions/
        0001_initial_schema.py
        0002_annotation_immutability_trigger.py
        0003_audit_append_only_and_role.py
        0004_runtime_database_roles.py
        0005_phase6_hardening.py
    services/
      review.py                           # Annotation lifecycle, 409 conflict detection, bulk-accept, single-label delete guard
      audit.py                           # Append-only audit writes and summarized review events
    storage/
      base.py                             # StorageBackend Protocol & validate_storage_key
      local.py                            # LocalStorageBackend (atomic tmp+replace writes)
    worker/
      processor.py                        # Dataset/export processing, run claiming and recovery
      maintenance.py                      # Batched dataset/export/reset-token expiry
      main.py                             # Polling, retention scheduler, graceful shutdown
  tests/
    test_phase0_contracts.py
    test_phase1_yolo.py
    test_phase1_e2e_postgres.py
    test_phase2_review_and_export.py
    test_phase3_text.py
    test_phase4_admin_and_roles.py
    test_phase5_history_audit.py
    test_phase5_pagination.py
    test_phase6_security.py

frontend/
  src/
    api/client.ts                         # Cookie + X-CSRF-Token fetch wrapper (user, review, export, admin endpoints)
    components/
      BoxEditor.tsx                       # Interactive canvas bbox editor + keyboard shortcuts + autosave
      LabelTable.tsx                      # Text classification review table + bulk accept + keyboard shortcuts
      AdminConsole.tsx                    # Admin models/versions/users/runs/stats and metrics console
      AuditLogPanel.tsx                  # Filterable admin audit log
      RunTimeline.tsx                    # Owner-scoped run event timeline
      PredictionViewer.tsx                # Phase 1 read-only bbox viewer
    App.tsx                               # Auth/reset, image and text review, exports, admin console
```

---

## 4. Important Notes & Conventions Discovered

1. **External reference repo:** `D:\Software_project_from_github\road-damage-api-main` was used **only** for `best.onnx`, `CLASS_NAMES = {0: "D00", 1: "D10", 2: "D20", 3: "D40"}`, dual YOLOv8 output decoding (`Nx6` embedded NMS + raw YOLOv8), and `sample_dataset.zip`. Do not copy its routes or static UI.
2. **Import locations:** `TaskType`, `DataType`, and `AnnotationKind` are in `app.adapters.base`; `RunStatus`, `DatasetStatus`, `AnnotationStatus`, etc. are in `app.core.contracts`.
3. **Alembic:** `alembic.ini` requires `qualname` on `[logger_sqlalchemy]` and `[logger_alembic]` (already fixed).

4. **SQLAlchemy `JSONB` `None` vs SQL `NULL`:** `Annotation.original` and `Annotation.current` use `JSONB(none_as_null=True)` so Python `None` binds as SQL `NULL` (required for `ck_annotations_added_original_null` and `ck_annotations_deleted_current_null`).

---

## 5. Phase 6 Gate and Next Step

Phase 5 (AUD-01 through AUD-04 and JOB-09) remains complete. The API and worker use separate non-superuser roles; each role has only SELECT and INSERT privileges on audit_logs, backed by a mutation-blocking trigger. The owner-scoped run timeline and filtered audit log use opaque keyset cursors and are available in the frontend.

Phase 5 gate: backend/tests/test_phase5_history_audit.py connects as both runtime roles and verifies audit updates and deletes are denied. It also checks review-summary throttling, persisted edits, admin.view_user_data, audit filters, and paginated run events.

Phase 6 adds authentication throttling and single-use password reset, bounded retention jobs,
admin operational metrics, hardened proxy headers and ZIP limits, separate migration/runtime/
maintenance credentials, and backup/restore scripts. Bootstrap credentials are supplied only to
the migration service. See docs/RUNBOOK.md for deployment and recovery steps.

Phase 6 gate evidence from the latest verification:

- ruff check app tests and mypy app tests passed.
- Full pytest suite passed: 36 tests against a newly created disposable PostgreSQL 16 database.
- Frontend TypeScript build and Vite production bundle passed. The machine's npm launcher could
  not access its user-profile path, so the installed Node entry points were run directly.
- docker compose config --quiet passed. The Docker daemon was unavailable, so Compose containers
  were not started.
- A disposable PostgreSQL 16 restore drill passed with the read-only maintenance role, restored
  migration metadata and a sentinel row, then verified storage archive extraction. The host only
  has PostgreSQL 18 client tools; its generated SET transaction_timeout line was omitted for
  PostgreSQL 16 compatibility. The committed Compose drill uses matching postgres:16-alpine
  tools.

Phase 7 is later roadmap work. Wait for the owner to choose it before starting.

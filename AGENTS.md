# Annotation Wizard: agent instructions

Annotation Wizard is a web platform that runs a registered ONNX model over an uploaded dataset, lets the user review and correct the predictions, and exports a clean labelled dataset. Version 1 supports two model types: image object detection (bounding boxes) and text classification (single label per CSV row).

## Source of truth

- `docs/SPEC.md` is the full technical specification. Read it before writing code.
- `docs/diagrams.md` holds the same diagrams as text (Mermaid): system, ER, run states, annotation lifecycle, activity, sequence, adapter classes, use cases, roadmap.
- If the spec is ambiguous or two parts disagree, do not guess silently. Record the question and the choice you made in `docs/DECISIONS.md`, then continue.
- Items marked **Decided** in the spec (decision log, section 1.7) are fixed. Items marked **Proposed** are defaults: follow them unless the owner changes them.

## How to work

1. Build one phase at a time, in the order of section 14 of the spec. Start with Phase 0 (contracts), then Phase 1.
2. Stop at the end of each phase. Do not start the next phase until the gate for the current one passes.
3. Every phase ships with tests. A phase is done when its gate in section 14 is demonstrably met (show the command or test that proves it).
4. Keep commits small and named for what they change.
5. Do not add features from the spec's non-goals (section 1.3). No arbitrary code upload, no training, no multi-label text, no segmentation, no teams.

## Rules that must not be broken

**Adapters**
- The core contains no model-specific logic. Everything specific to a model type lives in an adapter that implements the interface in section 5.2.
- Adapters never access the database or the network. They read only the paths they are given.
- Raise `ItemError` for one bad item (the run continues) and `AdapterError` for a problem that makes the whole run meaningless (the run fails).
- New model types are added by writing an adapter and registering it. They must not require changes to core services beyond registration.

**Annotations**
- Each annotation stores `original` (model output) and `current` (final value). Nothing else is kept: no per-edit history.
- `original` is never updated after creation. Enforce this in the service layer and with a database trigger.
- Status rules: `unchanged` (current equals original), `edited`, `deleted` (current is null, row kept), `added` (original is null). Deleting an `added` annotation removes the row.
- Box coordinates are stored in original image pixels, as `x_min, y_min, x_max, y_max`. Adapters undo any resizing or padding before storing.

**Models and files**
- Only ONNX artifacts are accepted. Never load pickle or PyTorch checkpoints.
- Admins upload artifacts, never code. Model versions are immutable once any run uses them.
- All file access goes through the `StorageBackend` interface. Never build file paths by hand.

**Runs and the worker**
- Runs execute in a separate worker process. The API never runs inference.
- The worker claims runs with `FOR UPDATE SKIP LOCKED`, updates a heartbeat, and requeues stalled runs.
- Processing is per item: write the annotations and the run item status in one transaction. A failing item is recorded and skipped.
- Run processing status and review status are separate fields.

**Security**
- Every query on user data is filtered by owner. A foreign resource returns 404, not 403.
- Validate uploads by decoding, not by extension. Enforce ZIP limits (member count, uncompressed size, ratio) and sanitize names.
- `audit_logs` is append-only (insert and select only for the application roles) and has no foreign keys.
- Never log passwords, tokens, or dataset content.

## Conventions

- Backend: Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL 16, ONNX Runtime (CPU). Type hints everywhere, `ruff` for lint, `mypy` for types, `pytest` for tests.
- Frontend: React with TypeScript and Vite.
- API: base path `/api/v1`, JSON, one error shape `{"error": {"code", "message", "details", "request_id"}}`, cursor pagination.
- Migrations follow expand then contract. Never drop a column the previous release still reads.
- Configuration comes from environment variables with documented defaults (section 12.2).
- Repository layout follows section 12.3 of the spec.

## Porting from an existing road-damage app

If an existing road-damage codebase is in the workspace, move its inference logic (pre-processing, ONNX call, post-processing) into the `yolo_detection` adapter. Do not leave model-specific code in the core or in route handlers.

# API v1 Contract Outline

Base path: `/api/v1`  
Auth: `httpOnly`, `Secure`, `SameSite=Lax` JWT cookie + CSRF header on state-changing requests.  
Errors: `{"error": {"code": "<slug>", "message": "<text>", "details": {}, "request_id": "<uuid>"}}`  
Pagination: `?limit=50&cursor=<opaque>` (default 50, max 200).  
Ownership: Foreign user resource IDs return `404` (never `403`), except admin read-only endpoints under `/admin`.

## Endpoints

| Group | Method & Path | Role | Notes |
|---|---|---|---|
| Auth | `POST /auth/register` | Guest | Email + password (≥10 chars) |
| Auth | `POST /auth/login` | Guest | Sets JWT cookie |
| Auth | `POST /auth/logout` | Any | Clears cookie |
| Auth | `GET /auth/me` | Any | Current user & role |
| Auth | `POST /auth/password-reset/request`, `/auth/password-reset/confirm` | Guest | Generic request response; expiring single-use token |
| Models | `GET /models` | User | Active models + active versions |
| Models | `GET /models/{id}` | User | Model + version details |
| Datasets | `GET /datasets`, `GET /datasets/{id}` | User | Own datasets + validation report |
| Datasets | `POST /datasets` | User | Multipart ZIP/CSV upload → `202` |
| Datasets | `PATCH /datasets/{id}` | User | Rename, set `text_column`, extend expiry |
| Datasets | `DELETE /datasets/{id}` | User | Soft-delete + async purge |
| Datasets | `GET /datasets/{id}/items` | User | Paginated items + thumbnails/previews |
| Runs | `POST /runs` | User | Create run (supports `Idempotency-Key`) → `202` |
| Runs | `GET /runs`, `GET /runs/{id}` | User | List/inspect own runs + progress |
| Runs | `GET /runs/{id}/events?limit=50&cursor=<opaque>` | User | Owner-scoped, newest-first run timeline (`run_events`) |
| Runs | `POST /runs/{id}/cancel` | User | Cancel queued/running run |
| Runs | `POST /runs/{id}/retry-failed` | User | Requeue failed items |
| Review | `GET /runs/{id}/items` | User | Filters: `review_status`, `label`, `min_confidence`, `edited`; sort: `confidence`, `ordinal` |
| Review | `GET /runs/{id}/items/{item_id}` | User | Item + all annotations (`original` & `current`) |
| Review | `POST /runs/{id}/items/{item_id}/annotations` | User | Add annotation (`status = added`) |
| Review | `PATCH /annotations/{id}` | User | Edit `current`; requires `expected_updated_at` (`409` on conflict) |
| Review | `DELETE /annotations/{id}` | User | Tombstone (`deleted`) or remove row if `added` |
| Review | `POST /annotations/{id}/reset` | User | Restore `current = original`, `status = unchanged` |
| Review | `POST /runs/{id}/items/{item_id}/reset` | User | Reset whole item to original |
| Review | `POST /runs/{id}/items/{item_id}/review` | User | Set item `reviewed` or `pending` |
| Review | `POST /runs/{id}/bulk-accept` | User | Accept all items above confidence threshold |
| Review | `POST /runs/{id}/mark-reviewed` | User | Mark run `reviewed` (requires all succeeded items reviewed) |
| Review | `GET /runs/{id}/stats` | User | Review quality signals |
| Exports | `POST /runs/{id}/exports`, `GET /runs/{id}/exports` | User | Request (`202`) and list exports |
| Exports | `GET /exports/{id}`, `GET /exports/{id}/download` | User | Status and binary ZIP download |
| Admin | `GET /admin/adapters` | Admin | Registered adapters + JSON schemas |
| Admin | `POST /admin/models`, `POST /admin/models/{id}/versions` | Admin | Register model & upload ONNX version |
| Admin | `POST /admin/model-versions/{id}/activate`, `.../retire` | Admin | Smoke-test on activate; retire version |
| Admin | `GET/POST /admin/users`, `PATCH /admin/users/{id}` | Admin | User/role/activation management |
| Admin | `GET /admin/runs`, `GET /admin/stats` | Admin | Read-only cross-user visibility |
| Admin | `GET /admin/metrics` | Admin | Queue, storage, upload, inference, adapter failure, and export latency snapshot |
| Admin | `GET /admin/audit-logs?actor_id=&action=&entity_type=&entity_id=&from=&to=&limit=50&cursor=<opaque>` | Admin | Filterable append-only audit log |
| Ops | `GET /health`, `GET /ready` | Public | Liveness & DB/storage readiness |

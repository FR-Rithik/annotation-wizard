# Operations Runbook

## Environment setup

The repository intentionally does not contain a `.env` file. Copy `.env.example` to `.env` for
local Compose interpolation. `.env` is ignored by Git; replace its local-only values before using
the application outside development.

For production, set `ENVIRONMENT=production`, a unique `SECRET_KEY`, secure app/worker/maintenance
database passwords, the migration database URL, `COOKIE_SECURE=true`, HTTPS `PUBLIC_BASE_URL`,
deployment-only `ALLOWED_ORIGINS`, bootstrap admin credentials, and working SMTP settings. The API
fails startup when required production settings still use local defaults. The `migrate` service is
the only service given the privileged migration URL and bootstrap admin credentials. The API and worker use their own roles, and
the backup service uses the read-only maintenance role.

The Compose web proxy applies a restrictive content policy, anti-framing and content-type headers,
and an IP request limit on authentication routes. Terminate external TLS in front of Compose and
set HSTS at that TLS terminator. The worker uses an internal network without outbound access and
mounts `/data/models` read-only.

## Retention

The worker checks retention every `MAINTENANCE_INTERVAL_SECONDS` (default 60 seconds) and processes
at most `RETENTION_BATCH_SIZE` records per pass. User datasets expire after 30 days and can be
extended from the dataset list. Exports expire after 30 days. Demo datasets and exports are removed
after 24 hours; demo retention cannot be extended. Dataset expiry deletes associated rows and files
while audit records remain. Export expiry removes its file and keeps the status record.

## Backups

Back up PostgreSQL and all of `/data` together. The script pauses the API and worker to keep the
database dump and storage archive consistent, then starts whichever of those services were running.
The backup service uses `aw_maintenance` to dump PostgreSQL and reads both storage volumes. Backup
folders are created under the ignored `backups/` directory, include SHA-256 checksums, and rotate
after 14 days by default.

Run from PowerShell in the repository root:

```powershell
.\scripts\backup.ps1
```

Schedule that command nightly with Windows Task Scheduler or the host's equivalent. Keep an
additional encrypted copy outside the server; the local backup directory alone does not protect
against disk loss.

## Restore drill

The drill restores the database dump into a uniquely named temporary PostgreSQL database, extracts
the storage archive to a temporary directory, verifies the Alembic version and table count, then
drops the drill database and temporary files. It does not overwrite the live database or storage.

```powershell
Get-ChildItem .\backups -Directory
.\scripts\restore-drill.ps1 -BackupName aw-backup-<timestamp>
```

Run a drill before first deployment and after storage or backup changes. For an actual disaster
restore, stop all services, restore the selected database and storage archive under the recovery
procedure for the host, verify ownership and permissions, then start the migration, API, and worker
services in that order.

## Metrics and health

- `GET /api/v1/health` reports process liveness.
- `GET /api/v1/ready` checks database and storage access.
- Admins can read `GET /api/v1/admin/metrics` for queue depth, run status, storage usage, recent
  uploads, inference latency percentiles, adapter failure rates, and export build latency.
- Structured request logs contain request ID, user ID, route, status, and duration. Request bodies,
  passwords, reset tokens, and dataset content are not logged.

The in-memory API limiter is paired with Nginx IP limits and is suitable for the current single API
process. Move account limits to a shared store before running multiple API processes or replicas.

## Common recovery tasks

- **Stuck run:** inspect the run heartbeat and worker logs by run ID. The worker requeues runs with
  stale heartbeats after `STALL_SECONDS`.
- **Full disk:** check backup retention and storage usage metrics, then adjust dataset/export TTLs
  or move verified backups off the host. Do not delete files manually from `/data`.
- **Adapter failure after deploy:** retire the affected model version in the admin console and roll
  back the application image if needed.
- **Lost admin access:** use password reset for an existing admin account. If the database has no
  admin account, set `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD` in `.env`, then run
  `docker compose run --rm migrate` to seed the initial admin. Bootstrap credentials are only
  available to the migration service; the API does not receive them.
- **Rotate runtime DB passwords:** stop API and worker, update `APP_DB_PASSWORD`,
  `WORKER_DB_PASSWORD`, and `MAINTENANCE_DB_PASSWORD` in `.env`, run `docker compose run --rm migrate`
  to apply the new role passwords, then recreate API and worker. Rotating `SECRET_KEY` invalidates
  all current sessions. The PostgreSQL cluster-owner password must be changed in PostgreSQL itself;
  editing `POSTGRES_PASSWORD` alone does not change an already initialized volume.
- **Password reset:** production sends a single-use link by SMTP. Development without SMTP returns a
  one-time token in the reset request response for local testing; it is never logged.

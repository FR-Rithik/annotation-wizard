# Annotation Wizard

Web platform that runs registered ONNX models over uploaded datasets, lets users review and correct predictions, and exports clean labelled datasets.

- **Specification:** [docs/SPEC.md](docs/SPEC.md)
- **Diagrams:** [docs/diagrams.md](docs/diagrams.md)
- **Agent Instructions:** [AGENTS.md](AGENTS.md)
- **Current State & Handoff Guide:** [docs/HANDOFF.md](docs/HANDOFF.md)

## Quick Start (Docker Compose)

Copy the tracked template to the ignored local environment file, then start the stack:

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Change the local admin password in `.env` before signing in. `.env` is ignored by Git; the
repository keeps only `.env.example` so credentials and deployment-specific values are not
committed.

- Web UI: `http://localhost:8080`
- API: `http://localhost:8000/api/v1/health`
- PostgreSQL: `localhost:5433` (configurable via `POSTGRES_HOST_PORT`)

The API, worker, and backup service use separate database roles. Set their passwords and other
production settings in `.env`; Compose defaults and `.env.example` values are for local development.
Only the one-shot `migrate` service receives `MIGRATION_DATABASE_URL`.

PostgreSQL integration tests truncate their target database. Set `TEST_DATABASE_URL` to a
disposable database owned by a migration-capable PostgreSQL account before running those tests;
without it, database integration tests are skipped rather than using the application database.

Operational procedures, backups, and restore drills are documented in
[docs/RUNBOOK.md](docs/RUNBOOK.md).

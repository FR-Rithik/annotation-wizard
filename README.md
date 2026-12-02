# Annotation Wizard

Web platform that runs registered ONNX models over uploaded datasets, lets users review and correct predictions, and exports clean labelled datasets.

- **Specification:** [docs/SPEC.md](docs/SPEC.md)
- **Diagrams:** [docs/diagrams.md](docs/diagrams.md)
- **Agent Instructions:** [AGENTS.md](AGENTS.md)
- **Current State & Handoff Guide:** [docs/HANDOFF.md](docs/HANDOFF.md)

## Quick Start (Docker Compose)

```powershell
docker compose up --build
```

- Web UI: `http://localhost:8080`
- API: `http://localhost:8000/api/v1/health`
- PostgreSQL: `localhost:5433` (configurable via `POSTGRES_HOST_PORT`)

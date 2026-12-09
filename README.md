# NEXUS

**Enterprise Knowledge Intelligence Platform** — permission-aware search and grounded answers over an organization's documents, with exact citations, abstention when evidence is insufficient, and tenant isolation enforced outside the AI.

> **Status: Phase 1 (foundations).** The application runs locally with real health checks, but has **no product features yet**: sign-in, documents, retrieval and answers arrive in later phases and are shown as unavailable in the UI. See [docs/STATUS.md](docs/STATUS.md).

## What NEXUS is designed to do

- Ingest PDF, DOCX, HTML, Markdown and CSV with provenance (document, version, page, section, offsets).
- Retrieve with dense vectors, **exact BM25**, and hybrid fusion with optional reranking, each measurable on a golden dataset.
- Enforce organization, collection and document permissions **before** any text reaches a reranker or model, with PostgreSQL as the only authority.
- Answer with validated citations, label facts versus inferences, flag conflicts, and abstain when evidence is missing — or show evidence only when no model is configured.
- Propagate revocation and deletion immediately; audit access decisions without logging document content.

## Run it locally

Requirements: Docker with Compose v2, [uv](https://docs.astral.sh/uv/) 0.11+, Node.js 22+ and pnpm 10 (`corepack enable`). No accounts, API keys or paid services.

```bash
git clone https://github.com/GaurikMehrotra/NEXUS.git && cd NEXUS
cp .env.example .env
docker compose -f infrastructure/docker-compose.yml up -d --wait
cd backend && uv sync --frozen
uv run --env-file ../.env alembic upgrade head
uv run uvicorn app.main:create_app --factory --port 8000
```

In a second terminal, from the repository root:

```bash
cd frontend && pnpm install --frozen-lockfile
pnpm dev
```

Open <http://localhost:3000>. The status page shows the live readiness of the API, PostgreSQL, Qdrant and object storage; stop one (`docker compose -f infrastructure/docker-compose.yml stop qdrant`) to see the degraded state. API docs are at <http://localhost:8000/api/v1/docs> (development only).

To run the API in a container instead of on the host, replace the last three backend commands with `docker compose -f infrastructure/docker-compose.yml --profile app up -d --build --wait`.

| Service | Port | Development credentials |
|---|---|---|
| API | 8000 | — |
| Frontend | 3000 | — |
| PostgreSQL 17 | 5432 | roles and passwords in `.env.example` (`*-dev-only`) |
| Qdrant | 6333 | API key `qdrant-dev-only` |
| S3-compatible store (versitygw) | 7070 | `nexus-dev-access-key` |

The development credentials are public by design. The API refuses to start with `NEXUS_ENV=production` while any of them, debug mode, development auth or wildcard CORS is configured.

If port 5432 is taken by a local PostgreSQL, stop it or set `NEXUS_PG_PORT` and update the URLs in `.env` to match.

## Checks

```bash
cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest --cov
```

```bash
cd frontend && pnpm lint && pnpm typecheck && pnpm test && pnpm build && pnpm test:e2e
```

Backend integration tests use the `nexus_test` database of the Compose stack. Playwright needs a browser once: `pnpm exec playwright install chromium`. After changing the API, regenerate the client types (CI fails when they are stale):

```bash
cd backend && uv run python -m app.openapi > ../frontend/src/lib/api/openapi.json && cd ../frontend && pnpm gen:api
```

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI service, Alembic migrations, tests |
| `frontend/` | Next.js application, unit and Playwright tests |
| `infrastructure/` | Docker Compose stack and database role provisioning |
| `scripts/` | Verification tools (BM25 reference check, license allow-list) |
| `docs/` | Architecture, security model, ADRs, roadmap, status |

## Documentation

| Topic | Document |
|---|---|
| Technical assessment (Phase 0 starting point) | [docs/00-technical-assessment.md](docs/00-technical-assessment.md) |
| Architecture | [docs/architecture.md](docs/architecture.md) |
| Data model and ERD | [docs/data-model.md](docs/data-model.md) |
| API conventions and endpoint plan | [docs/api.md](docs/api.md) |
| Authorization model | [docs/security/authorization.md](docs/security/authorization.md) |
| Threat model | [docs/security/threat-model.md](docs/security/threat-model.md) |
| Architecture decision records | [docs/adr/](docs/adr/README.md) |
| Roadmap and acceptance criteria | [docs/roadmap.md](docs/roadmap.md) |
| Free-tier deployment constraints | [docs/free-tier-constraints.md](docs/free-tier-constraints.md) |
| Third-party licenses | [docs/licensing/third-party-licenses.md](docs/licensing/third-party-licenses.md) |

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).

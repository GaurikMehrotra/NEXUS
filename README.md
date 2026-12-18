# NEXUS

**Enterprise Knowledge Intelligence Platform** — permission-aware search and grounded answers over an organization's documents, with exact citations, abstention when evidence is insufficient, and tenant isolation enforced outside the AI.

> **Status: Phases 0–12 merged; not deployed.** The application runs locally with sign-in, organizations, permission-aware documents, ingestion, keyword, dense (local BGE Small) and hybrid retrieval, evidence-only or generated answers with validated citations, administration and evaluation. No reranker is installed. See [docs/STATUS.md](docs/STATUS.md).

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

Open <http://localhost:3000>. You are sent to **Sign in**: with the default development configuration, any email address works and there is no password (the API signs a short-lived token; this mode does not exist in production). Create an organization, then invite a second address from *Invitations* and open the link it shows (in a private window) to see the invitation flow. The status page shows the live readiness of the API, PostgreSQL, the pgvector index and object storage; stop one (`docker compose -f infrastructure/docker-compose.yml stop storage`) to see the degraded state. API docs are at <http://localhost:8000/api/v1/docs> (development only).

To run the API in a container instead of on the host, replace the last three backend commands with `docker compose -f infrastructure/docker-compose.yml --profile app up -d --build --wait`.

| Service | Port | Development credentials |
|---|---|---|
| API | 8000 | — |
| Frontend | 3000 | — |
| PostgreSQL 17 with pgvector 0.8.1 | 5432 | roles and passwords in `.env.example` (`*-dev-only`) |
| S3-compatible store (versitygw) | 7070 | `nexus-dev-access-key` |

The development credentials are public by design. The API refuses to start with `NEXUS_ENV=production` while any of them, debug mode, development auth or wildcard CORS is configured.

### Authentication modes

| `NEXUS_AUTH_MODE` (API) / `NEXT_PUBLIC_AUTH_MODE` (web) | Use | Notes |
|---|---|---|
| `dev` | Local development and tests | In-memory key, any email, no passwords. The API refuses it when `NEXUS_ENV=production` and does not register `/auth/dev/token` outside development and test |
| `jwks` + `supabase` | Production with Supabase Auth | Set `NEXUS_AUTH_ISSUER`, `NEXUS_AUTH_JWKS_URL` (https) on the API, and `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` on the web app. Asymmetric keys only. **Not yet verified against a real Supabase project** (see `docs/STATUS.md`) |
| `hs256` | Legacy shared-secret projects | `NEXUS_AUTH_HS256_SECRET`, at least 32 characters; production requires it to be strong |

Roles and organizations never come from token claims: only the subject, the email and whether the email is verified are trusted ([ADR-006](docs/adr/006-authentication-verification.md)).

If port 5432 is taken by a local PostgreSQL, stop it or set `NEXUS_PG_PORT` and update the URLs in `.env` to match.

## Ingestion worker

Uploads are processed by a Postgres-backed job queue ([ADR-005](docs/adr/005-postgres-job-queue.md)). Set `NEXUS_WORKER_DATABASE_URL` (the `nexus_jobs` role) and either `NEXUS_WORKER_INPROCESS=true` (the API process runs the worker) or run it separately:

```bash
cd backend && uv run python -m app.jobs
```

## Embeddings

The default embedding provider is local `BAAI/bge-small-en-v1.5` (384 dims, MIT; [ADR-011](docs/adr/011-embedding-models-and-index-identity.md)). The model is never downloaded at start. Prepare it once from the pinned revision; each file is SHA-256 checked:

```bash
cd backend && HF_HUB_DISABLE_XET=1 uv run python -m app.ingestion.model_files prepare --cache-dir models
```

The Docker image does this at build time. Options:
- `NEXUS_EMBEDDING_PROVIDER=none`: keyword-only (documents end as `partially_processed`).
- `gemini`: `gemini-embedding-001` at 768 dims. It requires `NEXUS_GEMINI_EMBEDDING_API_KEY` and `NEXUS_GEMINI_EMBEDDING_PAID_TIER=true`; never use the unpaid tier for real documents.

Vectors are stored in PostgreSQL with pgvector (`nexus.chunk_embeddings`, [ADR-012](docs/adr/012-pgvector-in-postgres.md)), each row tagged with its model identity; one model never reads another's vectors. Switching models is a staged re-embed (`docs/runbooks.md`); searches fall back to keyword and say so until it completes. No reranker is installed.

Measurements: `cd backend && uv run pytest tests/bench -m bench -s -o addopts=""` and `uv run python -m tests.bench.measure_bge --cache-dir models`.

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

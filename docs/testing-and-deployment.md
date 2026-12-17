# Consolidated testing and deployment guide

Everything here is what you run, in order, with what to expect. A column or line saying "run by the assistant" means it was executed during development at the time noted in `docs/STATUS.md`; anything else has **not** been run and is yours to run. The branch stack is PR #5 → #6 → … → #12 (each based on the previous); merge in that order, retargeting each to `main` after its parent merges.

## 0. Decisions only you can make

1. **Embedding model: decided.** Local `BAAI/bge-small-en-v1.5` (384 dims, MIT) is the default; `gemini-embedding-001` (768 dims) is optional and **paid tier only** (ADR-011). No reranker is approved. Still yours: approving the licence-check exception for `py_rust_stemmers` (MIT file in the wheel, no metadata; see `scripts/check_licenses.py`), and whether to run embeddings in production at all (Render Free is not shown to fit; see `docs/free-tier-constraints.md`).
2. **Generation provider and key** (optional): Gemini or any OpenAI-compatible endpoint. Without one, answers are evidence-only.
3. **Demo scenario wording**: `docs/demo-scenarios.md` is my working definition; confirm or edit.

## 1. Environment

- Docker (compose v2), Python 3.12 + `uv`, Node 22 + `pnpm`, `psql`.
- `cp .env.example .env` (dev defaults only; never commit a real `.env`).
- `docker compose -f infrastructure/docker-compose.yml up -d --wait` (PostgreSQL with pgvector, S3-compatible store). A data volume created before pgvector (the old `postgres-data`) is not reused; the new volume is `postgres-pgvector-data`.
- Test database: the Postgres init script creates `nexus` and `nexus_test` on first start. Export `NEXUS_MIGRATION_DATABASE_URL=postgresql+asyncpg://nexus_migrator:migrator-dev-only@localhost:5432/nexus_test`, then `cd backend && uv sync && uv run alembic upgrade head` (expect head `0010`).
- Embedding model (once, about 67 MB, pinned revision and SHA-256 checked; needs `huggingface.co` and its CDN): `cd backend && HF_HUB_DISABLE_XET=1 uv run python -m app.ingestion.model_files prepare --cache-dir models`. The API with the default `NEXUS_EMBEDDING_PROVIDER=local` refuses to start without it (it never downloads at start); set `NEXUS_EMBEDDING_PROVIDER=none` for keyword-only. `uv run python -m app.ingestion.model_files verify --cache-dir models` re-checks the files.

## 2. Static checks (fast)

```bash
cd backend && ruff check . ../scripts && ruff format --check . ../scripts && mypy
cd ../frontend && pnpm install && pnpm lint && pnpm typecheck   # typecheck generates route types first
```
Expect: no findings. Last run: 2026-12-10, all clean (see `docs/TESTING_FINAL_REPORT.md`).

## 3. Backend tests

```bash
cd backend && pytest                       # full suite incl. integration; coverage gate applies
NEXUS_TEST_MODEL_CACHE=models NEXUS_TEST_REQUIRE_MODEL=1 pytest   # also real BGE inference (as CI does)
python -m app.evaluation.injection         # expect: held on 14/14 fixtures (100%)
```
Without `NEXUS_TEST_MODEL_CACHE`, `tests/unit/test_bge_real_model.py` is skipped (and says so). Gemini embedding tests use a mocked transport only: they never call Google.
Last full run: 2026-12-10, see `docs/TESTING_FINAL_REPORT.md` for counts and coverage. Integration tests need the compose services; they are not skipped when those are down, they fail.

## 4. Frontend tests

```bash
cd frontend && pnpm test && pnpm build
pnpm exec playwright test e2e/scenarios.spec.ts e2e/a11y.spec.ts      # mocked API, desktop + mobile
pnpm exec playwright test                                            # all mocked specs
```
Playwright runs every spec on two projects, `desktop` (Desktop Chrome) and `mobile` (Pixel 7), against the production build. Last full run of Vitest and both Playwright projects: 2026-12-10 (`docs/TESTING_FINAL_REPORT.md`).

## 5. Full-stack browser tests (needs the compose stack and the API)

```bash
cd backend && uv run uvicorn app.main:create_app --factory --port 8000   # with .env: dev auth, in-process worker on
cd ../frontend && pnpm build && E2E_FULL_STACK=1 E2E_PORT=3000 pnpm exec playwright test
```
`E2E_PORT=3000` matters: the API only accepts the origin in `NEXUS_CORS_ORIGINS` (`http://localhost:3000` in `.env.example`); the default port 3100 is refused. Specs: documents, org, system and `demo.fullstack.spec.ts` (evidence-only answer, abstention, hostile document, search), on desktop and mobile. Last run: 2026-12-10 (`docs/TESTING_FINAL_REPORT.md`).

## 6. Evaluation

```bash
cd backend && pytest tests/integration/test_golden_v2.py
```
```bash
NEXUS_TEST_MODEL_CACHE=models uv run pytest tests/bench/test_bge_golden.py -m bench -s   # keyword vs dense vs hybrid, real BGE
```
Published results: `docs/evaluation-report.md` (BM25, and BGE dense/hybrid). With a generator configured, an administrator's evaluation run also reports answer behaviour and cost.

## 7. Performance and benchmarks (optional)

`pytest -o addopts="-ra --strict-markers" tests/bench` (ingestion, pgvector, BM25 scale). Figures from earlier runs are in `docs/free-tier-constraints.md`.

## 8. Deploy

Follow `docs/deployment.md` (Supabase with pgvector → Render → Vercel → seed → smoke), then walk `docs/demo-scenarios.md`. Operations: `docs/runbooks.md`.

## 9. Known limitations (carry into your sign-off)

- No reranker is installed (not approved). Dense and hybrid retrieval run on real BGE Small; Gemini embeddings were tested only against a mocked transport (no paid-tier key, no live call).
- BGE Small on Render Free is **not** shown to fit (371–455 MiB RSS measured on 4 cores); `render.yaml` stays keyword-only. 400-word chunks of dense text can exceed BGE's 512-token input (tail not embedded; BM25 still covers it).
- Switching embedding model: `POST /orgs/{org}/embeddings/reindex` per organization until `GET …/embeddings/status` says `ready`; searches fall back to keyword (and say so) meanwhile; old collections are kept until you remove them (`docs/runbooks.md`).
- Gemini and OpenAI-compatible adapters were never called against a real endpoint; model answer quality, faithfulness and cost are unmeasured.
- Supabase Auth has never been exercised against a real project; deployment steps are unexecuted.
- BM25 sufficiency threshold (`NEXUS_ANSWER_MIN_BM25_SCORE`) depends on corpus size; tune on your corpus.
- Authorized-set computation costs about 0.15 ms per document (BM25 ≈ 1.6 s at 10k documents); fine for the demo, a limit at scale.
- Rate limiting is in-process (single instance); daily budgets are database-backed.
- A database transaction is held while the model answers (bounded by the generator timeout).
- Conflicts are those reported by answers ("detected"), not a standalone detector; discovery is keyword-only when embeddings are off or their index is incomplete.
- Accessibility: automated axe only; no manual screen-reader or dark-theme pass.
- Free tiers pause or sleep (see runbooks); figures verified 2026-12-09.

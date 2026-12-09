# Testing and deployment guide (running draft)

Updated per phase; the final consolidated version is written when Phase 12 completes.
Nothing here is claimed as passing unless `docs/STATUS.md` says it was run.

## Environment

```bash
docker compose -f infrastructure/docker-compose.yml up -d --wait
cd backend && python -m venv .venv && source .venv/bin/activate && pip install -e '.[dev]'
export NEXUS_MIGRATION_DATABASE_URL=postgresql+asyncpg://nexus_migrator:migrator-dev-only@localhost:5432/nexus_test
alembic upgrade head
```

## Order of execution

1. Backend static checks: `cd backend && ruff check . ../scripts && ruff format --check . ../scripts && mypy`
2. Backend tests: `pytest` (expect all pass; coverage gate applies)
3. Frontend: `cd frontend && pnpm install && pnpm lint && pnpm tsc --noEmit && pnpm test && pnpm build`
4. Playwright (mocked): `pnpm e2e`; full-stack specs need the compose stack and `NEXUS_*` dev env.
5. Optional benches: `pytest -o addopts="-ra --strict-markers" tests/bench`

## Generation (Phase 6)

Leave `NEXUS_GENERATOR_PROVIDER=none` for evidence-only answers. For a real model set provider, model, and key (gemini) or base URL (openai_compatible), then ask a question in the Ask page. Model output quality and the cost fields are only verifiable with a real provider.

## Security checks (Phase 7)

```bash
cd backend
python -m app.evaluation.injection      # expect: held on 14/14 fixtures (100%)
pytest tests/unit/test_injection.py tests/unit/test_az_traceability.py tests/integration/test_abuse_controls.py
```

Tune with `NEXUS_RATE_LIMIT_*` and `NEXUS_BUDGET_*` (0 disables). Tests that exceed limits reset the in-process limiter themselves.

## Administration (Phase 8)

```bash
cd backend && pytest tests/unit/test_csv.py tests/integration/test_admin.py
cd ../frontend && pnpm vitest run src/features/admin
```

Open `/dashboard` as an owner or admin; expand "How is this counted?" on any figure to see its SQL. `/audit` has date filters and Export CSV.

## Advanced features (Phase 9)

```bash
cd backend && alembic upgrade head   # applies 0008 (bookmarks)
pytest tests/integration/test_insights.py
cd ../frontend && pnpm vitest run src/features/insights
```

`/insights` (admin), `/bookmarks`, "Export CSV" in Ask and the audit log, "Related documents" under Search.

## Browser tests (Phase 10)

```bash
cd frontend && pnpm install && pnpm build
pnpm exec playwright test e2e/scenarios.spec.ts e2e/a11y.spec.ts          # desktop + mobile, mocked API
E2E_FULL_STACK=1 pnpm exec playwright test e2e/demo.fullstack.spec.ts   # needs compose stack + API running, no model key
```

`@axe-core/playwright` is MPL-2.0 (dev dependency only, not shipped).

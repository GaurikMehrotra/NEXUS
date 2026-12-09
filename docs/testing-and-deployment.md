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

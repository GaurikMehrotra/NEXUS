# NEXUS — final testing and verification report

Date: 2026-12-10. Branch `phase-12/deployment` (top of the PR stack #5 → #13). Tested code commit: `3981942` (pushed; remote SHA verified). This report and the guide corrections follow in a docs-only commit.

> Historical record of 2026-12-10. Qdrant has since been replaced by pgvector ([ADR-012](adr/012-pgvector-in-postgres.md)); current evidence is in [STATUS.md](STATUS.md).

Every result below was produced by a command actually run in this session, unless it says **NOT RUN**, **NOT VERIFIED** or **BLOCKED**. Mocked or local results are labelled as such and are not counted as live verification.

## A. Environment

| Item | Value |
|---|---|
| Machine | Ephemeral Linux cloud container (Linux 6.18, 4 vCPU), no production access |
| Python / Node / pnpm | 3.12.3 / 22.23.5 / 10.28.0 |
| Playwright | 1.63.0, Chromium; projects `desktop` (Desktop Chrome) and `mobile` (Pixel 7) |
| Services | Docker 29.9 with the repository's compose file: PostgreSQL 17.12, Qdrant 1.20.3, versitygw 1.12.0 (local, development passwords only) |
| API for full-stack, seed and smoke | Run on the host with `uvicorn app.main:create_app --factory` and the compose API's development settings (development auth, in-process worker). The API container image could not be built here because the sandbox's TLS proxy certificate is not available inside `docker build`; CI builds and runs that image. |
| Databases | Local only: `nexus_test` (test suite), `nexus` (full-stack, seed, smoke), `nexus_verify` (fresh-migration check). No production, shared or personal database was touched; no data was reset outside these local databases. |
| Credentials | None for Supabase, Render, Vercel, Gemini or any OpenAI-compatible endpoint. The local `.env` (git-ignored) holds development values only. |
| Embedding model / reranker | Not installed (awaiting the owner's approval; PR #5). |

## B. Results

| Check | Where | Result |
|---|---|---|
| Backend lint and format (ruff), strict types (mypy, incl. scripts) | local | PASS, no findings |
| Backend full suite with coverage (unit + integration, real Postgres/Qdrant/S3) | local, final code | **PASS: 532 passed, 0 skipped, 0 failed; coverage 93.71% (gate 90%)** |
| Backend full suite before fixes (baseline `92a3e5a`) | local | 517 passed, 0 skipped, 93.17% |
| Security and authorization suites (RLS context, tenant isolation, access engine and API, migrations and privileges, auth verification, AZ traceability, injection, CSV formula neutralization, abuse controls, answer validation, answering) | local | PASS: 182 passed (also included in the full run) |
| Injection evaluation (`python -m app.evaluation.injection`) | local, deterministic | PASS: server-side controls held on 14/14 fixtures |
| Golden set v1 + v2 tests | local | PASS: 4 passed |
| Golden v2 retrieval metrics (BM25, k=5, 102 questions) | local | recall@5 0.9605, precision@5 0.4967, MRR 0.9123, nDCG@5 0.9238; answerable recall@5 0.9516; conflict and injection recall@5 1.0; **restricted leaks 0**; unanswerable questions that still returned passages 10/14; hostile passages flagged 1/6; latency p50/p95 16/24 ms. Same as `docs/evaluation-report.md`; no expectation was changed. |
| Dense, hybrid, hybrid+rerank retrieval | — | **NOT VERIFIED** with a real model (none approved); covered only by test doubles. The API reports them as unavailable. |
| Migrations from an empty database | local Postgres 17 | PASS: upgrade head → upgrade head again (no-op) → downgrade base → upgrade head → `alembic check` (no drift); head `0008`; 27/27 `nexus` tables have RLS enabled **and forced** |
| `provision-roles.sql` re-run (idempotency) | local Postgres 17 | PASS (notices only) |
| Supabase roles, migrations, RLS and Data API exposure on a real Supabase project | — | **NOT VERIFIED / BLOCKED**: no Supabase project or credentials. The local checks above (and the `anon`/`authenticated` mirror roles in the test database) do **not** substitute for this. |
| Frontend lint (ESLint, 0 warnings), types (tsc with route typegen) | local | PASS |
| Frontend unit tests (Vitest) | local, final code | PASS: 20 files, 124 tests (baseline 19 / 122; +2 regression tests) |
| Generated API types current | local | PASS (no diff) |
| Production build (`next build`) | local | PASS |
| Playwright, mocked API, desktop + mobile | local, final build | PASS: 82 passed (41 per project), 0 skipped, 0 flaky |
| Playwright full stack (real API, Postgres, Qdrant, S3), desktop + mobile | local, final build | PASS: 10 passed; repeated 5× with 6 workers: 50 passed |
| Mobile documents flake | local + CI logs | **Root-caused and fixed** (see C1). Before the fix: reproduced deterministically (2/2 failed with the CI error). After: 10/10 on the reproduction, 50/50 full-stack repeats, 30/30 mobile repeats earlier |
| Seed script against a local API | local, development auth | PASS after fix C2: 10 documents uploaded (`executive-compensation` restricted, the rest internal); second run skipped all 10 (idempotent, same organization) |
| Smoke script against a local API | local | PASS without token (3 checks) and with token + org (5 checks incl. search returning passages). Negative checks: bad token → FAIL, exit 1; unreachable API → FAIL, exit 1 (fixed, C3) |
| Generator adapters (Gemini, OpenAI-compatible) — request/response contract | local, **mocked transport** | PASS: 13 new contract tests, adapter coverage 42% → 100%. This is **not** a live-provider test. |
| Live model answers (generation quality, faithfulness, cost, latency) | — | **NOT VERIFIED**: no provider credentials. No model calls were made (request budget used: 0). Answering was exercised with a test double and with the evidence-only path (no generator) end to end. |
| Secret scan (gitleaks v8.28.0, full history) | local | PASS: no leaks |
| Python dependency audit (pip-audit, runtime deps) | local | PASS: no known vulnerabilities |
| npm dependency audit (high/critical) | local | PASS: none |
| License allow-list | CI only | PASS in CI (see E); not re-run locally |
| API container image builds and runs as non-root | CI only | PASS in CI; **NOT RUN** locally (sandbox limitation, see A) |
| Deployment (Render, Vercel, Supabase, Qdrant Cloud), smoke against a deployment | — | **NOT RUN** by instruction |
| Manual accessibility (screen reader), real devices | — | **NOT RUN**; automated axe checks only (included in the Playwright counts) |

## C. Defects found and fixed

1. **Lists could show stale data after a write made during their first load** (frontend; cause of the mobile documents flake). TanStack Query reuses an in-flight fetch when a query that has no data yet is invalidated, so a list whose first GET was sent before a mutation committed kept the pre-write result. In CI run 48305763798 the API log shows the first `GET /collections` for the failing organization taking 306 ms, overlapping the `POST`, and no refetch afterwards; the UI stayed on "No collections yet". Users could hit the same thing on a slow connection. Fix (`07e2b51`): the app's `QueryClient` (`frontend/src/lib/query-client.ts`) cancels such first fetches before invalidating, for all 31 invalidation sites. Regression: a unit test that fails with the stock client and passes with the fix, plus a temporary browser reproduction (delayed first list load) that failed 2/2 before and passed 10/10 after (not committed). No test was weakened.
2. **`scripts/seed_demo.py` failed on every run** with HTTP 422: it created the organization without the `slug` the API requires. Fix (`b659306`): send slug `acme-demo`. Regression: `backend/tests/unit/test_ops_scripts.py` validates the seed's requests against the API's own input models; it fails on the old script.
3. **`scripts/smoke.py` crashed with a traceback when the API was unreachable** (exit code was still 1). Fix (`b659306`): report the failure and stop. Regression test in the same file.
4. **Testing guide inaccuracies** (`docs/testing-and-deployment.md`): wrong API start command (`app.main:app` does not exist; it is `app.main:create_app --factory`), missing `E2E_PORT=3000` for full-stack runs (the API's CORS allows only port 3000 by default), `tsc` without route type generation, and outdated "not run" statements. Corrected; deployment instructions unchanged.

Test additions without a product defect: mocked contract tests for the two generator adapters (`3981942`).

The fixes are on `phase-12/deployment` only. Defect 1 also exists on the lower branches of the stack (PR #6–#12); it disappears there once the stack is merged in order.

## D. Limitations and what remains unverified

- **Supabase**: roles, migrations, RLS, Data API exposure and Supabase Auth have never run against a real project.
- **Live model providers**: no Gemini or OpenAI-compatible endpoint has been called; answer quality, faithfulness, cost and latency are unmeasured. Mocked contract tests show that the adapters follow the documented APIs, not that a provider accepts them today.
- **Embeddings and reranking**: no model installed; dense, hybrid and rerank have only been tested with test doubles. Golden metrics are BM25 only.
- **Deployment**: nothing deployed; seed and smoke ran against a local API only.
- **API container image**: built and run in CI only.
- Golden v2 shows 10 of 14 unanswerable questions still returning passages (BM25 returns lexical matches; the answering layer's sufficiency threshold decides abstention) and 1 of 6 hostile passages flagged by the detector (the hostile text is in a separate chunk; server-side controls held on all 14 injection fixtures). These are measured behaviours, documented in `docs/evaluation-report.md`, not test failures.
- Known design limits are listed in `docs/testing-and-deployment.md` §9 (in-process rate limiting, transaction held during generation, authorized-set cost at scale, axe-only accessibility).

## E. CI status

The workflow `.github/workflows/ci.yml` has four jobs, run on every pull request: Backend (ruff, mypy, migrations up/down/up, `alembic check`, full pytest with the 90% gate, OpenAPI currency, image build as non-root), Frontend (ESLint, typecheck, Vitest, API type currency, build, Playwright mocked on desktop and mobile), End-to-end (compose stack with the API container, full-stack Playwright on desktop and mobile) and Security and licenses (gitleaks full history, pip-audit, pnpm audit, license allow-list). Nothing in the workflow skips tests conditionally; the only skipped steps in a green run are the failure-only log and artifact uploads.

| Commit | Run | Result |
|---|---|---|
| `92a3e5a` (baseline) | 48313916632 | success, all 4 jobs ran: backend 517 passed, Vitest 122, Playwright mocked 82, full stack 10 |
| `3981942` (fixes) | 48655087491 | success, all 4 jobs ran: backend 532 passed (93.71%), Vitest 124, Playwright mocked 82, full stack 10, security and licenses passed; skipped steps: only the failure-only uploads |

The docs-only commit that adds this report triggers another run on the pull request (#13); its result is not recorded here because it did not exist when this file was written.

## F. Conclusion

All checks that can run without external accounts were run on the final code and pass: backend (532 tests, 93.71% coverage), frontend unit, build, mocked and full-stack browser tests on desktop and mobile, migrations, role provisioning, seed, smoke, golden and injection evaluations, secret scan and dependency audits. Three genuine defects were found and fixed with regression tests, including the root cause of the mobile documents flake.

The project as a whole is **not** fully verified: Supabase configuration, live model providers, embedding/reranking and deployment remain **NOT VERIFIED**, because no credentials or approved model were available and deployment was out of scope.

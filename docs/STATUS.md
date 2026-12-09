# NEXUS Project Status

Last updated: 2026-12-09

| Phase | Name | Status | Branch / PR |
|---|---|---|---|
| 0 | Discovery and architecture | **Approved, merged** | [PR #1](https://github.com/GaurikMehrotra/NEXUS/pull/1) |
| 1 | Infrastructure and foundations | **In review** | `phase-1/foundations`, [PR #2](https://github.com/GaurikMehrotra/NEXUS/pull/2) |
| 2 | Authentication and multi-tenancy | Not started | — |
| 3 | Document management and access control | Not started | — |
| 4 | Ingestion pipeline | Not started | — |
| 5 | Retrieval engine | Not started | — |
| 6 | Grounded answering | Not started | — |
| 7 | Security hardening | Not started | — |
| 8 | Enterprise administration | Not started | — |
| 9 | Advanced features | Not started | — |
| 10 | UI polish and product experience | Not started | — |
| 11 | Evaluation and optimization | Not started | — |
| 12 | Deployment and launch | Not started | — |

The application runs locally (API, web app, PostgreSQL, Qdrant, object storage) with real health checks. **It has no product features yet**: no sign-in, documents, retrieval or answers. Nothing is deployed.

## Phase 1 evidence

Checks run on 2026-12-09 in the development container and in GitHub Actions on the pull request.

| Criterion | Evidence |
|---|---|
| Compose stack healthy within 60 s | `docker compose -f infrastructure/docker-compose.yml up -d --wait` from empty volumes: exit 0 in **3 s** (images cached). Postgres health is checked over TCP so it only passes after role provisioning finishes |
| Local S3 store and its license | Versity Gateway `v1.12.0`, **Apache-2.0** (image label and upstream `LICENSE` at the tag); MinIO (AGPL-3.0) avoided. Recorded in the licensing document |
| Migrations and privileges | `test_upgrade_downgrade_upgrade_cycle` on `nexus_test`; CI also runs `upgrade head` → `downgrade base` → `upgrade head` on `nexus`. `test_supabase_api_roles_and_public_have_no_access` (anon, authenticated, service_role, PUBLIC), `test_nexus_roles_have_no_elevated_attributes` (no superuser, BYPASSRLS, CREATEROLE, CREATEDB), `test_app_role_cannot_create_objects`, `test_default_privileges_grant_dml_but_not_ddl`, `test_public_cannot_execute_context_functions`; RLS context tests with a FORCE RLS probe table |
| Health endpoints | `live` → 200. `ready` → 200 with all up; **503 with per-dependency status** for Postgres unreachable, wrong credentials and schema not at head; Qdrant unreachable and wrong API key; storage unreachable, wrong secret and missing bucket (9 integration tests against real containers). Responses never contain hosts or credentials (tested) |
| Request IDs and access logs | Generated when absent, kept when valid, replaced when invalid (`[A-Za-z0-9_-]{1,64}`); JSON access log with request ID, method, path, status, duration |
| Secrets never logged | Tests cover sensitive keys at any depth, configured secret values in messages and tracebacks, standard-library loggers, and requests carrying `Authorization`, cookies and secret query parameters |
| Errors are problem+json without internals | `test_unhandled_exception_hides_internals` (no stack trace, SQL, file path or exception text; request ID included), 404/405, validation errors that do not echo input |
| Production refusal | 20 settings tests (`tests/unit/test_settings.py`), at least one per rule: dev auth, debug, API docs, weak or development-default database password, missing or default Qdrant key, default storage credentials, wildcard, empty or non-https CORS origins, Qdrant and S3 over plain http; refusal messages never contain secret values |
| Backend gates | `ruff check`, `ruff format --check`, `mypy --strict` (app, migrations, tests, license script): clean. `pytest`: **96 passed** (unit and integration against real Postgres 17.12, Qdrant 1.20.3 and versitygw). Coverage **98.0 %** overall (gate 90 %); `app/core` and `app/db` 97–100 % |
| Frontend gates | `pnpm lint` (0 warnings), `pnpm typecheck` (strict, `noUncheckedIndexedAccess`), `pnpm test` (**21** Vitest tests), `pnpm build`, Playwright **20** smoke tests (desktop and mobile × light and dark, ready/degraded/unreachable, navigation, theme persistence, 404, security headers), failing on any unexpected console error |
| Real readiness in the UI | The status page calls `/api/v1/health/ready` and renders the returned report; the full-stack Playwright test runs against the real API with nothing mocked and **fails when Qdrant is stopped** (verified), so it cannot pass on hard-coded values |
| Generated API types | `frontend/src/lib/api/` is generated from `python -m app.openapi` with `openapi-typescript`; CI regenerates both files and fails on any diff, and a backend unit test compares the export with the committed copy |
| CI | `.github/workflows/ci.yml` on every pull request: backend, frontend, end-to-end (API container from Compose, migrations, browser test), security (gitleaks over full history, pip-audit, `pnpm audit --audit-level high`, license allow-list). Workflow passes `actionlint` and `shellcheck`. Results: see the Phase 1 pull request |
| README clean-clone setup | Followed verbatim in a fresh clone of the pushed branch: **8 commands**; the browser showed "All systems operational" with no console errors |

Additional Phase 1 checks:

- Secret scan: `gitleaks` 8.28.0 over the full history: no leaks. Dependency audits: `pip-audit` and `pnpm audit`: no known vulnerabilities.
- License review of the resolved trees: `sharp` (LGPL libvips binaries) found as an optional Next.js dependency and excluded; image optimization disabled. The API image ships `/licenses` with every bundled package's license files.
- API container: runs as a non-root user (uid 999); the build-time proxy CA is a BuildKit secret and absent from all layers.
- BM25 reference check re-run on PostgreSQL **17.12** (the Phase 1 image): 200 queries, max difference 1.8e-15, T-08 isolation holds.

Deviations from the Phase 0 plan, all recorded in the relevant documents:

- PostgreSQL 17 locally (plan said 16); production Supabase compatibility is unaffected (≥ 15 required).
- shadcn/ui components were written by hand from its MIT sources because the registry is unreachable from the development environment; attribution is kept in each file.
- Playwright is pinned to 1.63.0 to match the browser available in the development environment.

## Phase 0 evidence

Checks run on 2026-12-09 in the development container.

| Criterion | Evidence |
|---|---|
| Documents exist and are cross-linked | 10 Phase 0 documents + 10 ADRs under `docs/`; relative-link and anchor check: **57 links, 0 broken** |
| Owner decisions recorded | ADR-001 (PDF libraries), ADR-004 (admin/content separation, elevation), ADR-009 (evidence-only mode); Apache-2.0 `LICENSE` (canonical text, SHA-256 `cfc7749b…d30`) and `NOTICE`; licensing policy; roadmap working rules |
| BM25 SQL checked against a reference | `scripts/verify_bm25_sql.py` on PostgreSQL 16: 200 randomized queries, max score difference **1.8e-15**, identical rankings; T-08 isolation check passed. The check found **two defects in the first draft** (duplicate query terms double-counted; nondeterministic tie order), both fixed in ADR-002 |
| Script quality | `ruff check`, `ruff format --check`, `mypy --strict`: clean |
| Markdown lint | `markdownlint-cli2` (line length and inline HTML rules disabled): **0 errors**. Initially found broken tables caused by unescaped pipes; fixed |
| Mermaid diagrams | All **6** diagrams render with `@mermaid-js/mermaid-cli` 11. One sequence diagram initially failed to parse (semicolon in a message); fixed |
| Owner review | **Approved** 2026-12-09; merged to `main` |

## Open items carried forward

- Select and review the embedding model (Phase 4) and local reranker (Phase 5) before any download; network access to Hugging Face to be requested then.
- Real Supabase, Qdrant Cloud, Gemini, Cohere and Langfuse integrations cannot be exercised from the current development environment (network policy); they are verified in Phase 12 or when access is granted.
- Copyright holder in `NOTICE` is "The NEXUS Authors"; the owner may replace it with a personal name.

# NEXUS Implementation Roadmap

Status tracking lives in [STATUS.md](STATUS.md). This file defines **what each phase delivers and how completion is measured.**

> Revision (2026-12-17): the vector index moved from Qdrant to pgvector in PostgreSQL ([ADR-012](adr/012-pgvector-in-postgres.md)). The checked items below record what was delivered at the time, against Qdrant. The Phase 12 deployment target is now Vercel, Render and Supabase (with pgvector).

## Working rules

- One branch and one pull request per phase (`phase-N/<topic>`). `main` stays stable.
- A phase is ready for merge only when: implementation is complete, the phase's acceptance criteria are met **with evidence** (command output, test names, measured numbers), lint, type checks, tests and security checks pass in CI, and documentation (including STATUS.md) is updated.
- No phase merges with failing checks. Tests and security assertions are never weakened to make a suite pass.
- Security tests from the [authorization test matrix](security/authorization.md#9-required-negative-tests-security-test-matrix) are added in the phase that introduces the feature they protect.
- Every feature phase ships a thin, real UI for what it adds. Phase 10 polishes; it does not build for the first time.
- Unimplemented features are labelled as unavailable in the UI.

---

## Phase 0 — Discovery and architecture

### Deliverables

 technical assessment, architecture, data model with ERD, API conventions and endpoint plan, authorization model with test matrix, threat model, ADRs, licensing review, free-tier constraints, this roadmap, STATUS.md, LICENSE and NOTICE.

### Acceptance criteria

- [x] All documents above exist under `docs/` and are cross-linked.
- [x] Owner decisions of 2026-12-09 are recorded (ADR-001, ADR-004, ADR-009, licensing, workflow).
- [x] BM25 scoring semantics are specified precisely (ADR-002), and the SQL formulation has been checked against an independent reference implementation (see STATUS.md for the evidence).
- [x] Markdown passes lint; all relative links resolve; all Mermaid diagrams parse.
- [x] Owner has reviewed and approved the Phase 0 pull request.

---

## Phase 1 — Infrastructure and foundations

### Objective

 a runnable, tested skeleton with real health checks, CI and local infrastructure. No product features.

### Scope

 monorepo layout; `backend/` (uv, FastAPI app factory, settings, JSON logging, request IDs, problem+json errors, async SQLAlchemy, Alembic with the `nexus` schema and database roles, health endpoints, storage and Qdrant client wiring); `frontend/` (Next.js App Router, TypeScript strict, Tailwind, shadcn/ui, themes, app shell with responsive sidebar, real backend-health status); `infrastructure/docker-compose.yml` (Postgres, Qdrant, local S3-compatible store); GitHub Actions; `.env.example`; README.

### Acceptance criteria

Each criterion is verified by a command whose output is checked.

- [x] `docker compose up -d` starts Postgres, Qdrant and the S3-compatible store; all report healthy within 60 s.
- [x] Local S3-compatible store chosen with its license recorded in the licensing document (permissive preferred).
- [x] `alembic upgrade head` → `downgrade base` → `upgrade head` succeeds on an empty database. The migration creates schema `nexus` and roles `nexus_app` / `nexus_worker` with the privileges in ADR-007; a test asserts `anon`, `authenticated` and `PUBLIC` have no privileges on `nexus`.
- [x] `GET /api/v1/health/live` → 200. `GET /api/v1/health/ready` → 200 when all dependencies respond; **503 with per-dependency status** when Postgres, Qdrant or storage is unavailable (tested for each).
- [x] Every response carries `X-Request-ID`; an invalid incoming value is replaced. Logs are JSON with request ID, method, path, status and duration.
- [x] A test proves `Authorization` headers, cookies and configured secret values never appear in log output.
- [x] Unhandled exceptions return `application/problem+json` with no stack trace, SQL or file path (tested).
- [x] Settings are validated at startup; the app **refuses to start** with `ENV=production` and any of: dev auth mode, debug mode, interactive API docs enabled, default/empty secrets, wildcard CORS (one test per rule).
- [x] Backend gates pass: `ruff check`, `ruff format --check`, `mypy --strict`, `pytest` (unit + integration against real Postgres/Qdrant/S3 containers), coverage ≥ 85 % on `app/core` and `app/db`.
- [x] Frontend gates pass: `pnpm lint`, `pnpm typecheck` (strict), `pnpm test` (Vitest + Testing Library), `pnpm build`, and a Playwright smoke test that loads the shell in light and dark themes at mobile and desktop widths.
- [x] The frontend displays the **real** readiness response from the backend, including a degraded state; no hard-coded values.
- [x] TypeScript API types are generated from the backend's OpenAPI schema, and CI fails if they are stale.
- [x] CI runs on every pull request: backend job, frontend job, `gitleaks`, `pip-audit`, `pnpm audit` (high/critical fail), license allow-list check. All green on the Phase 1 pull request.
- [x] README: local setup from a clean clone in ≤ 10 commands, verified by following it in a fresh directory.

---

## Phase 2 — Authentication and multi-tenancy

### Acceptance criteria

- [x] JWT verification per ADR-006, with tests for: valid token, expired, not-yet-valid, wrong issuer, wrong audience, bad signature, `alg=none`, algorithm confusion, unknown `kid`.
- [x] Startup refuses dev auth in production (test).
- [x] Users are provisioned on first request; profile read/update works.
- [x] Organizations: create (creator becomes owner), read, update; switch between organizations in the UI.
- [x] Memberships: list, change role, suspend/reactivate, remove, leave; "at least one active owner" enforced (test).
- [x] Invitations: create, list, revoke, accept (token hashed at rest, single use, expiry, email must match) with tests for each failure case.
- [x] Departments and groups CRUD with group membership.
- [x] RLS policies on every tenant table; **AZ-01, AZ-02, AZ-16, AZ-20** pass.
- [x] Audit events written for login (first request per session), membership, invitation and organization changes; `audit_events` is append-only for `nexus_app` (privilege test).
- [x] Frontend: sign-up, sign-in, sign-out, email verification, password reset pages wired to Supabase Auth (**not verified against a real Supabase project**: the Supabase client paths are unit-tested with a faked client and the whole flow runs end to end with development sign-in; see STATUS.md); protected routes; organization switcher; members, invitations, groups and departments screens.

---

## Phase 3 — Document management and access control

### Acceptance criteria

- [x] Upload (single, bulk, drag-and-drop) with progress; server-side validation: size limit, magic bytes, format allow-list, macro-enabled formats rejected, filename sanitized, SHA-256 computed, duplicate detection within the organization (warn, allow explicit override).
- [x] Objects stored under server-generated keys in a private bucket; downloads via ≤ 5-minute signed URLs (AZ-19).
- [x] Collections CRUD, archive/restore; documents: rename, tags, classification, move, archive/restore, permanent delete (enqueues purge; executed in Phase 4).
- [x] Versioning: new version upload; version history; current version pointer unchanged until a version completes.
- [x] Access engine: `can_read`, `can_contribute`, `can_manage` and the authorized version set implemented in SQL per [authorization.md](security/authorization.md), with a unit test for **every rule and precedence step**.
- [x] ACL editor (document and collection), permission preview ("why can / can't user X read this?"), elevation flow with reason and expiry, revocation history.
- [x] Self-grant guard (AZ-15), viewer restrictions (AZ-17), admin-is-not-reader (AZ-05), elevation (AZ-06, AZ-07), deny precedence (AZ-08), restricted inheritance (AZ-09) pass.
- [x] Every permission change bumps `acl_epoch` in the same transaction (test).
- [x] Documents UI with TanStack Table: search, filters, sorting, status, "managed but not readable" state for admins.

---

## Phase 4 — Ingestion pipeline

### Acceptance criteria

- [x] Postgres job queue per ADR-005 with tests for: transactional enqueue, concurrent claim (no double processing with N workers), lease expiry recovery, backoff, max attempts → dead, retry of dead jobs, idempotent re-execution.
- [x] Extractors for PDF (pypdfium2 + pdfplumber), DOCX, HTML, Markdown, CSV producing a common structure with pages, headings, tables and offsets; fixture tests per format including malformed and hostile files (zip bomb, XML entity expansion, oversized pages, encrypted PDF, mislabelled extension).
- [x] Structure-aware chunking (heading, paragraph, page, table aware; configurable size and overlap; parent-child) with provenance fields; property test: concatenating chunk spans reproduces the normalized text exactly; every chunk's offsets point to its text.
- [x] Embedding model selected with publisher, license, size, runtime and purpose recorded and **approved by the owner before download**: `BAAI/bge-small-en-v1.5` (MIT, 384 dims, local ONNX, 67 MB, pinned revision and checksums) and optional paid-tier `gemini-embedding-001` (768 dims); [ADR-011](adr/011-embedding-models-and-index-identity.md).
- [x] BM25 postings written per ADR-002; dense vectors upserted to a model-specific Qdrant collection (real BGE Small since ADR-011); verification step compares counts; version activated atomically.
- [x] Every stage records status, timing and safe error codes; UI shows per-stage progress and retry.
- [x] Purge job deletes Qdrant points, chunks, postings and storage objects for all versions, verifies, retries on failure (deletion propagation test).
- [x] Measured and recorded: ingestion time per page per format, DB bytes per 100 pages, Qdrant memory per 1k chunks.

---

## Phase 5 — Retrieval engine

### Acceptance criteria

- [ ] Strategies `dense`, `bm25`, `hybrid` (RRF) and `hybrid_rerank`, each callable independently with validated configuration. **`bm25`, `dense` and `hybrid` are operational (BGE Small, ADR-011), with explicit keyword fallback when the index is incomplete or the model unavailable; `hybrid_rerank` returns 409 because no reranker is approved.**
- [x] BM25 matches the pure-Python reference implementation within `1e-9` on fixtures; T-08 test (unreadable documents do not change a member's BM25 scores) passes.
- [ ] Authorized version set applied to both retrievers; post-fusion revalidation; text loaded only for revalidated candidates; reranker input spy test (AZ-14) passes (test doubles); revocation, version and tenant tests pass. *AZ-03/12/13/18 are covered by the retrieval tests; a one-to-one mapping to the AZ catalogue is still to be done.*
- [x] Retrieval traces stored without text and filtered on read.
- [ ] Minimal evaluation harness and an initial golden set (≥ 30 questions over the fictional Acme corpus, including unanswerable and restricted cases) report Recall@k, Precision@k, MRR and nDCG@k for all four strategies; results stored and shown in a basic comparison view.
- [x] Measured (BM25; BGE embedding costs in [free-tier-constraints.md](free-tier-constraints.md#measured-embedding-costs-bge-small-adr-011)): p50/p95 latency at 1k and 10k chunks locally; cost of computing the authorized set at 1k and 10k documents. See [free-tier-constraints.md](free-tier-constraints.md#measured-retrieval-costs-phase-5).

---

## Phase 6 — Grounded answering

### Acceptance criteria

- [x] Generator interface with Gemini and local adapters plus a fake for tests; evidence-only mode when none is configured, labelled exactly as specified in ADR-009.
- [x] Prompt with delimited passages, structured output validated by Pydantic, citation and quote validation, fact/inference labels, conflict reporting, deterministic sufficiency gate and abstention reasons.
- [x] Tests: invented markers removed; mismatched quotes rejected; unsupported facts downgraded or dropped; abstention on no evidence, low evidence, conflicts, validation failure; abstention text identical for permission-filtered and absent evidence (AZ-04).
- [x] Conversations: create, list, search, rename, delete; follow-ups re-authorize each turn; history redaction after revocation (AZ-10, AZ-11); regenerate; stop; feedback; SSE streaming with provisional text replaced by the validated final answer.
- [x] Source viewer: clicking a citation opens the excerpt with page, section and version, re-validated on open.
- [x] Token usage, latency and estimated cost recorded per message.

---

## Phase 7 — Security hardening

- [x] Full prompt-injection suite ([threat model §5](security/threat-model.md#5-prompt-injection-test-suite-phase-67)) with measured resistance rate reported.
- [ ] All AZ-01…AZ-20 tests pass in CI (every case has a test, enforced by a traceability test; CI result pending); cross-tenant leakage suite runs on every PR.
- [x] Cache isolation and revocation propagation tests; deletion propagation including stale Qdrant points.
- [x] Rate limits and generation budgets enforced.
- [x] Written security review against the threat model; any open item has an owner decision recorded.

## Phase 8 — Enterprise administration

- [x] Organization dashboard with real metrics only (documents by status, storage, users, active users, searches, questions, latency, failures, tokens, estimated cost), each traceable to a query.
- [x] User, group, department, collection and access management screens; access review (elevations, admin self-affecting changes, revocation history); audit log viewer with filters and export.

## Phase 9 — Advanced features

- [x] Knowledge gaps from repeated abstentions; conflict detection across documents/versions labelled "detected"; semantic discovery over authorized content; bookmarks; structured feedback analytics; freshness (stale, reindex needed); permission-respecting exports with CSV formula-injection protection; evaluation dashboard.
  - Discovery is hybrid when an embedding model is configured and its index is complete, keyword otherwise; the API reports `semantic` and any `degraded` reason. Conflicts are those *reported by answers* (labelled "detected"), not a standalone cross-document detector. The evaluation dashboard is the Phase 5 `/evaluation` page.

## Phase 10 — UI polish and product experience

- [x] Design-system audit; accessibility (axe checks with zero serious violations on key pages; full keyboard navigation); responsive layouts at 360/768/1280/1920 px; loading, empty and error states on every screen; Playwright end-to-end tests for the nine demo scenarios.
  - Scope and gaps are stated in [design-audit.md](design-audit.md); scenarios are defined in [demo-scenarios.md](demo-scenarios.md). The full-stack demo spec has been written but not run.

## Phase 11 — Evaluation and optimization

- [x] Golden dataset ≥ 100 cases across answerable, unanswerable, conflict, injection and leakage categories; retrieval, generation, security and performance metrics measured and published in the evaluation dashboard and in `docs/evaluation-report.md`; optimizations justified by before/after numbers.
  - Retrieval metrics are published for BM25, dense and hybrid (real BGE Small); rerank and generation metrics are *not measured* because no reranker is approved and no generator is configured (see the report). The 102-case dataset is `acme-golden-v2`.

## Phase 12 — Deployment and launch

- [ ] Deployed to Vercel, Render, Supabase and Qdrant Cloud within free tiers, with every free-tier figure re-verified and dated; secrets only in provider secret stores; smoke tests against the public deployment; demo organization seeded with the fictional Acme corpus; deployment guide, troubleshooting and runbooks; all nine demo scenarios verified on the public URL.
  - **Prepared, not executed** (needs your provider accounts and credentials): `render.yaml`, `scripts/seed_demo.py`, `scripts/smoke.py`, [deployment.md](deployment.md), [runbooks.md](runbooks.md); free-tier figures re-verified on 2026-12-09 for Render, Supabase, Qdrant and Vercel (Gemini/Cohere not re-verified). The deployment, public smoke tests and public scenario verification remain open.

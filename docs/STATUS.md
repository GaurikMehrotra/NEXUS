# NEXUS Project Status

Last updated: 2026-12-17

The repository was recreated on 2026-12-16 with its history preserved. The links for phases 0–12 point to pull request numbers in the earlier repository, so they may not open. In the current repository, [PR #1](https://github.com/GaurikMehrotra/NEXUS/pull/1) updates the secret-scan fingerprints and [PR #2](https://github.com/GaurikMehrotra/NEXUS/pull/2) adds the embedding models.

| Phase | Name | Status | Branch / PR |
|---|---|---|---|
| 0 | Discovery and architecture | **Approved, merged** | [PR #1](https://github.com/GaurikMehrotra/NEXUS/pull/1) |
| 1 | Infrastructure and foundations | **Approved, merged** | [PR #2](https://github.com/GaurikMehrotra/NEXUS/pull/2) |
| 2 | Authentication and multi-tenancy | **Approved, merged** | [PR #3](https://github.com/GaurikMehrotra/NEXUS/pull/3) |
| 3 | Document management and access control | **Approved, merged** | [PR #4](https://github.com/GaurikMehrotra/NEXUS/pull/4) |
| 4 | Ingestion pipeline | **Merged** | [PR #5](https://github.com/GaurikMehrotra/NEXUS/pull/5) |
| 5 | Retrieval engine | **Merged** | [PR #6](https://github.com/GaurikMehrotra/NEXUS/pull/6) |
| 6 | Grounded answering | **Merged** | [PR #7](https://github.com/GaurikMehrotra/NEXUS/pull/7) |
| 7 | Security hardening | **Merged** | [PR #8](https://github.com/GaurikMehrotra/NEXUS/pull/8) |
| 8 | Enterprise administration | **Merged** | [PR #9](https://github.com/GaurikMehrotra/NEXUS/pull/9) |
| 9 | Advanced features | **Merged** | [PR #10](https://github.com/GaurikMehrotra/NEXUS/pull/10) |
| 10 | UI polish and product experience | **Merged** | [PR #11](https://github.com/GaurikMehrotra/NEXUS/pull/11) |
| 11 | Evaluation and optimization | **Merged** | [PR #12](https://github.com/GaurikMehrotra/NEXUS/pull/12) |
| 12 | Deployment and launch | **Merged** (deployment itself not performed) | [PR #13](https://github.com/GaurikMehrotra/NEXUS/pull/13) |
| — | Approved embedding models (BGE Small local; optional paid Gemini) | **In review** | `feature/semantic-embeddings-bge` ([PR #2](https://github.com/GaurikMehrotra/NEXUS/pull/2)) |
| — | Vectors in PostgreSQL with pgvector (Qdrant removed); Supabase deployment guide | **In review** | `feature/pgvector-store` (stacked on PR #2) |

The application runs locally (API, web app, PostgreSQL with pgvector, object storage) with real health checks, sign-in, organizations, members, invitations, departments, groups, an audit log, document upload and storage, collections, versioning, ACLs and elevation. Uploaded documents are extracted, chunked, keyword-indexed and embedded with the local `BAAI/bge-small-en-v1.5` model by a background worker (status `completed`; `partially_processed` when embeddings are switched off with `NEXUS_EMBEDDING_PROVIDER=none`). Keyword, dense and hybrid retrieval and grounded answers are available; reranking is not (no reranker is approved). Nothing is deployed.

## pgvector (ADR-012) evidence — in review

Design: [ADR-012](adr/012-pgvector-in-postgres.md). Checks run on 2026-12-17 in the development container against PostgreSQL 17.8 with pgvector 0.8.1 (image pinned by digest) and versitygw.

| Criterion | Evidence |
|---|---|
| Storage and identity | `nexus.chunk_embeddings` (migration 0010): every row carries its model key, organization, document and version, and no text. The database refuses a vector whose length contradicts its `dimensions`. Deleting a chunk deletes its vectors (`tests/integration/test_embeddings.py`, 27 tests) |
| Isolation | searches filter on the configured model's key (another model never reads these vectors) and on the authorized versions. Forced row-level security hides other organizations' vectors even from a query that does not filter on them (tested as the API role) |
| Query plans | each dense search is planned for its own values (`plan_cache_mode = force_custom_plan`). A cached generic plan made a 20k-chunk search take 1.3 s instead of 35 ms. A test checks the setting is applied, and fails when it is removed (checked by mutation) |
| Readiness and migration | `vector_store` readiness checks the extension and the table, and is down when migration 0010 is missing (tested). Migration 0010 stops with the exact command to run when pgvector is not installed (checked by hand). Downgrade to base and upgrade to head are clean; `alembic check` reports no drift |
| Retrieval quality | golden set v2 with real BGE on pgvector: all 135 metrics identical to the Qdrant implementation |
| Resources | see [free-tier-constraints.md](free-tier-constraints.md#measured-vector-storage-and-render-free-emulation-pgvector-adr-012): 2.2 KB per 384-d chunk; 20k chunks p50 34 ms. Render Free emulated with Docker at 512 MB and 0.1 CPU with one ONNX thread: 359 MiB peak, hybrid search p50 0.38 s |
| Gates | `ruff`, `ruff format`, `mypy --strict` (158 files): clean. `pytest` with the real model required: **603 passed**, coverage 93.4 %. `pnpm lint`, `tsc`, Vitest (124), `pnpm build`, and Playwright full stack (10, real API with BGE and pgvector, desktop and mobile): passed |

### Not verified / open (pgvector)

- Not run on Supabase or Render. Not checked: Supabase's pgvector version and CPU speed, Render's real memory and CPU, and the network latency between them. The deployment guide lists what to check and how to fall back to keyword-only.
- Vectors stored in Qdrant by an earlier deployment are not migrated; an administrator runs the reindex after the upgrade (runbooks).
- Search is exact; past about 100k readable chunks per organization an approximate index needs evaluation (ADR-012).

## Embedding models (ADR-011) evidence — in review

Design: [ADR-011](adr/011-embedding-models-and-index-identity.md). Checks run on 2026-12-13/14 in the development container against real PostgreSQL 17, Qdrant 1.20.3 and versitygw.

| Criterion | Evidence |
|---|---|
| Real BGE inference | `tests/unit/test_bge_real_model.py` (9): 384-dimension normalized vectors, deterministic, batch-invariant, query instruction applied, semantic neighbours above unrelated text, long input truncated (not rejected) and counted. Runs from the pinned, checksum-verified cache; CI prepares the cache and *requires* these tests (`NEXUS_TEST_REQUIRE_MODEL=1`) |
| Adapters and configuration | `tests/unit/test_embedding.py` (40): identity and collection names, vector validation (count, dimensions, NaN/inf, all-zero), empty and batched input, settings validation (no unapproved model/dimension, Gemini needs key **and** paid-tier flag, key is a secret), tampered or missing model files refused. **Gemini: mocked transport only** (task types, 768 dims, header key, 100-text batches, retries with bounded backoff and capped `Retry-After`, no retry on 4xx, malformed responses, no text or key in logs) |
| Index identity and isolation | `tests/integration/test_embeddings.py` (24): per-model collection with identity metadata and payload indexes; a collection built for another model, or without identity, is refused; wrong-size vectors refused; reprocessing and deletion remove vectors from every model's collection; dense search confined to the caller's organization |
| Migration | model switch re-embeds into a new collection and keeps the old one; bounded batches without double-queuing; interrupted job retried without duplicates; job for another model refused; chunks rewritten during embedding are never recorded; status and audited reindex endpoints (admin only) |
| Degraded modes | an embedding outage or incomplete index falls back to keyword retrieval with `degraded` in the response and a UI notice; another model's vectors are never used; no restricted document returned in any mode; dense neighbours alone never count as evidence for an answer |
| Golden set v2 (real BGE) | dense Recall@5 1.000 vs BM25 0.961, MRR 0.976 vs 0.912, 0 restricted leaks in every strategy; see [evaluation-report.md](evaluation-report.md#bge-small-dense-and-hybrid-adr-011) |
| Resources | API container with the model: 371 MiB idle, 384 MiB peak under 8 concurrent hybrid searches; query embedding p50 4.5 ms (4 threads) / 14 ms (1 thread); see [free-tier-constraints.md](free-tier-constraints.md#measured-embedding-costs-bge-small-adr-011) |
| Gates | `ruff`, `ruff format`, `mypy --strict`: clean. `pytest` with real-model tests: 605 passed, coverage 93 %. `alembic` upgrade/downgrade/upgrade and `alembic check` clean. `pnpm lint`, `tsc`, Vitest (124), `pnpm build`, Playwright smoke (82) and full-stack (10, real API with the model): passed. `pip-audit`: no known vulnerabilities. Licence allow-list: passes with one recorded exception pending owner approval (`py_rust_stemmers`, MIT file in the wheel, no metadata) |

### Not verified / open (embeddings)

- **Gemini embeddings have never been called live** (no paid-tier key was available); only a mocked transport was tested.
- ~~Render Free compatibility is not claimed~~ (updated by the pgvector work: an emulation at 512 MB / 0.1 CPU fits, but Render itself is not measured; see above). At the time, the API with the model measured 371–455 MiB RSS on a 4-core development CPU, and `render.yaml` kept `NEXUS_EMBEDDING_PROVIDER=none`.
- Chunks of up to 400 words can exceed BGE's 512-token input (dense numeric text: ~820 tokens); their tail is not in the vector (BM25 still indexes it). Ingestion reports `truncated_inputs`. Chunk size was not changed.
- The golden corpus is small (38 chunks) and lexically friendly; dense precision@5 is lower than BM25 (0.23 vs 0.50) because dense always fills the result list, and injection-category MRR is lower (0.87 vs 1.00).
- Old collections are not removed automatically; see the reindex runbook. (With pgvector: an old model's vectors are not removed automatically.)

## Phase 5 evidence (in progress)

| Criterion | Evidence |
|---|---|
| BM25 exactness | `test_retrieval.py::test_bm25_matches_the_reference_implementation`: SQL scores equal a pure-Python reference within 1e-9 on real postings and the real analyzer (including repeated terms and stop-word-only queries) |
| T-08 | an unreadable restricted document with every query term does not change a member's scores or results |
| Authorization | revocation is effective on the very next request; cross-tenant search is 404; archived documents and unfinished versions are not served; candidate revalidation equals the full authorized set; reranker input contains only revalidated text (test doubles) |
| Fusion and filters | RRF unit tests with hand-computed values; collection, document, tag and classification filters; deduplication of identical passages; admin-only parameter overrides with validated ranges |
| Traces | no text stored; filtered to the viewer on read; other members get 404 |
| Evaluation | 40-question golden set over the fictional Acme corpus (32 answerable incl. 6 paraphrases, 4 unanswerable, 4 restricted); metrics Recall@k, Precision@k, MRR, nDCG@k, leaks; BM25 baseline at k=5: Recall 0.906, MRR 0.906, nDCG 0.906, Precision 0.472, 0 leaks; stored runs and a comparison page |
| Measurements | [free-tier-constraints.md](free-tier-constraints.md#measured-retrieval-costs-phase-5) |

### Not verified / open in Phase 5

- ~~`dense` and `hybrid` are not operational~~: superseded by the embedding work above (BGE Small). `hybrid_rerank` remains unavailable: no reranker is approved.
- The authorized-set cost (about 0.15 ms per document) dominates latency at 10 000 documents.
- Per-organization retrieval configuration and the side-by-side compare endpoint are not built.
- The golden set is small and lexically friendly; its BM25 numbers are a baseline, not a quality claim.

## Phase 4 evidence

Checks run on 2026-12-09 against real PostgreSQL, Qdrant and versitygw; CI results are on the pull request.

| Criterion | Evidence |
|---|---|
| Job queue (ADR-005) | `test_job_queue.py`: transactional enqueue (rollback leaves no job), idempotency keys, concurrent claim by N workers with no double processing, lease expiry and heartbeat, backoff, `max_attempts` → `dead`, retry of dead jobs, worker role isolation under RLS |
| Extractors | `test_extractors.py`: PDF, DOCX, HTML, Markdown, CSV; hostile inputs (zip bomb, XML entity expansion, encrypted PDF, oversized and corrupt files, mislabelled extensions) fail with safe codes |
| Chunking | `test_chunking.py`: property test (chunk text equals the normalized-text span; spans cover the text), overlap, parent–child, tables, limits |
| Pipeline | `test_ingestion.py`, `test_ingestion_failures.py`: stages and status, per-stage runs, provenance (pages, offsets, headings), BM25 postings, Qdrant vectors with count verification, atomic activation, versioning (new version serves only when complete, failed new version leaves the old one serving), retries, duplicate jobs, partial processing, deletion races |
| Purge | deletion-propagation test: Qdrant points, chunks, postings, storage objects and all versions removed; verification failure is retried; refuses documents that are not tombstoned |
| API | `test_ingestion_api.py`: processing status, structure (paginated), reprocess, admin job list and dead-job retry, 404 for invisible documents, drain endpoint token, in-process worker started by the app lifespan |
| UI | per-stage processing panel with reprocess (Vitest); full-stack Playwright spec checks upload → `Partly processed` → stage list |
| Gates | `ruff`, `ruff format`, `mypy --strict`: clean. `pytest`: 459 passed, coverage 94 % (gate 90 %); `alembic check` clean. `pnpm lint`, `tsc`, `pnpm test` (110), `pnpm build`: clean |
| Measurements | [free-tier-constraints.md](free-tier-constraints.md#measured-ingestion-costs-phase-4) |

### Not verified / open in Phase 4

- ~~Embedding model: not selected~~ (superseded: BGE Small approved and implemented, see the embedding section above). At the time of Phase 4 the pipeline ran keyword-only (`NEXUS_EMBEDDING_PROVIDER=none`); versions end `partially_processed`. The local provider adapter, real embedding timings and Qdrant memory with real vectors need the owner's approval of a specific model (proposal in the Phase 4 report).
- Vector indexing is tested with a deterministic test double, not a real model.
- Measurements use a synthetic corpus; Qdrant memory is a process RSS delta and is noisy.

## Phase 3 evidence

Checks run on 2026-12-09 in the development container against real PostgreSQL 17, Qdrant and versitygw; CI results are on the pull request.

| Criterion | Evidence |
|---|---|
| Upload validation | `tests/unit/test_upload_validation.py` (42): magic bytes, DOCX structure, macro-enabled formats, legacy OLE, encrypted and bomb-like archives, mislabelled extensions, binary text. `test_documents_api.py` (28): size limit enforced while streaming, filename sanitized, SHA-256, duplicate warning listing only visible documents and explicit override |
| Private storage, signed URLs (AZ-19) | Server-generated keys `orgs/{org}/documents/{doc}/v{n}-{id}`; objects deleted if the transaction fails; download URLs expire (tested against the real S3 store with a short TTL) and are capped at 300 s; every download audited with `via_elevation` |
| Collections and documents | CRUD, archive/restore, rename, tags, classification, move, permanent delete (tombstone + `purge_document` job, executed in Phase 4); ETag/`If-Match` |
| Versioning | New versions queue an `ingest_version` job in the same transaction; `current_version_id` stays null until Phase 4 completes processing; non-current versions limited to managers and the uploader |
| Access engine in SQL | `test_access_engine.py` (53): every rule and precedence step of `document_decision`, wrappers, `authorized_versions`, `acl_epoch` triggers, constraints and RLS |
| AZ-05 to AZ-09, AZ-15, AZ-17 | Admin-is-not-reader, elevation (explicit, expiring, revocable, audited), deny precedence, restricted inheritance, self-grant guard (readable set compared before and after the change in the same transaction), viewer restriction: `test_access_api.py` (24) and `test_documents_isolation.py` (6) |
| `acl_epoch` | Bumped by row-level triggers on grants, elevations, memberships, group members, documents and version status, in the same transaction (tested per trigger) |
| Backend gates | `ruff`, `ruff format --check`, `mypy --strict`, `alembic check`, OpenAPI current: clean. `pytest`: **370 passed**, coverage **95 %** (gate 90 %) |
| Frontend gates | `pnpm lint` (0 warnings), `tsc`, `pnpm test`: **109** tests, `pnpm build`, `pnpm audit`: clean. Playwright mocked: **50** (documents list/detail/collections with overflow checks at phone and desktop widths, upload with duplicate override). Full stack against the real API: upload, list, detail, archive (`documents.fullstack.spec.ts`) |

Found by the full-stack test and fixed: a render loop on the documents page (TanStack Table reset its page index on every render, freezing navigation) and uploads sent before the target collection had loaded.

### Not verified in Phase 3

- Processing status stays `queued`: nothing consumes the ingest job until Phase 4, and the UI says so.
- Permanent delete only tombstones and enqueues the purge; objects, chunks and vectors are removed by the Phase 4 purge job.
- Playwright layout checks cover a 412 px phone and a desktop viewport in Chromium only.

## Phase 2 evidence

Checks run on 2026-12-09 in the development container against real PostgreSQL 17, Qdrant and versitygw; CI results are on the pull request.

| Criterion | Evidence |
|---|---|
| JWT verification (ADR-006) | `tests/unit/test_auth_verification.py` (44 tests): valid, expired, not-yet-valid, wrong issuer, wrong audience, bad signature, `alg=none`, algorithm confusion (HS256 with a public key as secret, and a key/header algorithm mismatch), unknown `kid` (with the 30 s refresh rate limit), key rotation, JWKS outage with and without cached keys, symmetric keys in a JWKS never used, malformed tokens, missing required claims, invalid identity claims, unverified email reported (not rejected) |
| Dev auth refused in production | `tests/unit/test_settings.py` (production rules incl. dev auth; https JWKS and frontend URL; strong HS256 secret) and `test_identity_api.py` (the dev token route is not registered outside development/test) |
| Provisioning, profile | `test_identity_api.py` (12 tests): first-request provisioning, one `auth.login` audit event per session, token roles and organizations ignored, profile validation, email change, account conflict |
| Organizations and memberships | `test_orgs_members_api.py` (22 tests): creator becomes owner, slug rules, ETag/`If-Match` (412), org limit, member field visibility by role, pagination and invalid cursors, admins cannot touch owners, **last active owner protected** (demote, remove, leave, suspended owners do not count) and a **concurrency test** (two owners demoting each other: exactly one succeeds), suspend → 404 → reactivate, leave, remove, department assignment, `acl_epoch` bumps |
| Invitations | `test_invitations_api.py` (15 tests): token shown once and only its SHA-256 stored, single use, wrong email 403, unverified 403, expired/revoked/used 410, unknown/malformed 404, already a member 409, duplicate pending 409, owner role 422, `Idempotency-Key` required/replay/mismatch, rate limit 429, list, pagination, revoke |
| Departments, groups, audit | `test_groups_departments_audit_api.py` (6 tests): CRUD, name conflicts, group membership (idempotent, cross-organization 404, removed with the member), audit filters and pagination, no secrets in audit events |
| Tenant isolation | `test_tenant_isolation.py` (9 tests): **AZ-01** every org-scoped endpoint (20 requests) returns the same 404 for outsiders and nothing changes in the database; foreign resource IDs under your own organization are 404; **AZ-02** extra body fields 422, query/token claims ignored; **AZ-20** forced RLS on every tenant table with unfiltered SQL, no context sees zero rows, cross-tenant inserts and moves rejected; **AZ-16** via the suspension test above |
| Audit append-only | `UPDATE`, `DELETE` and `TRUNCATE` on `audit_events` are `permission denied` for `nexus_app`; `DELETE` on `users`/`organizations` denied; RLS enabled **and forced** on every table in `nexus` (queried from `pg_class`) |
| Schema drift | `alembic check` reports none (CI step); a negative test proves the comparison detects a missing column |
| Backend gates | `ruff check`, `ruff format --check`, `mypy --strict`: clean. `pytest`: **217 passed**, coverage **95.4 %** (gate 90 %). Migration 0002 upgrade/downgrade/upgrade verified |
| Frontend gates | `pnpm lint` (0 warnings), `pnpm typecheck`, `pnpm test`: **98** tests, `pnpm build`, `pnpm audit`: clean. Playwright with a mocked API: **46** (23 specs × desktop and mobile) including sign-in redirect and `?next=` safety, sign-out, onboarding, organization switching, invitation acceptance with the token removed from the address bar, admin screens, and **horizontal-overflow assertions at 412 px and desktop widths** |
| Full stack, nothing mocked | `org.fullstack.spec.ts` against the real API and PostgreSQL (desktop and mobile): sign in → create organization → invite → wrong account refused → guest joins → single-use link → guest sees no admin navigation → owner suspends the guest, who loses access → every step in the audit log → sign out; and the last owner cannot leave |
| Generated API types | Regenerated; CI diff check applies |

### Not verified in Phase 2

- **Supabase Auth has not been exercised against a real project** (no network access from the development environment). The Supabase paths of the sign-up, sign-in, email-verification, password-reset and update-password pages are tested only with a faked Supabase client (error mapping, PKCE redirect URLs, neutral reset response); the confirmation and reset **emails and links have not been seen working**. JWKS verification is tested against a mock JWKS server, not Supabase's endpoint. Everything else runs end to end with development sign-in.
- `NEXUS_AUTH_MODE=hs256` (legacy shared secret) is unit-tested only.
- Playwright layout checks cover a 412 px phone and a desktop viewport, not tablets or other browsers (Chromium only).

### Deviations from the Phase 0 design

Recorded in [data-model.md](data-model.md): `text` with a lowercase CHECK instead of `citext`; audit decision value `not_applicable`; extra tables `auth_sessions` and `idempotency_keys`; the users policy is a row policy (co-members of the current organization) instead of a view.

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

- Embedding model: approved and implemented (ADR-011). A reranker is **not approved**; nothing reranker-related is installed.
- Real Supabase, Qdrant Cloud, Gemini, Cohere and Langfuse integrations cannot be exercised from the current development environment (network policy); they are verified in Phase 12 or when access is granted.
- Copyright holder in `NOTICE` is "The NEXUS Authors"; the owner may replace it with a personal name.

## Phase 6 evidence (grounded answering)

Run by the assistant: ruff, mypy, 11 unit tests (validation, prompt) and 8 integration tests (answering, with a fake generator), 3 Vitest tests plus the sidebar tests, tsc, eslint. All passed at the time of writing.

Not run: full backend/frontend suites, Playwright, any real model provider. The Gemini and OpenAI-compatible adapters are written against the providers' documented request shapes but have never called a real endpoint. Streaming: adapters are non-streaming, so SSE carries status events and then the validated final answer; no unvalidated text is ever shown. A database transaction is held open while the model runs (bounded by `NEXUS_GENERATOR_TIMEOUT_SECONDS`).

## Phase 7 evidence (security hardening)

Run by the assistant: ruff, mypy, `python -m app.evaluation.injection` → "Server-side controls held on 14/14 fixtures (100%)" (deterministic controls only; see security-review.md for scope), unit tests for injection and AZ traceability, 4 integration tests for rate limits, budgets, end-to-end injection and cache isolation. Not run: full suites, CI for this branch, any live model.

## Phase 8 evidence (administration)

Run by the assistant: ruff, mypy, CSV unit tests, 2 admin integration tests (dashboard metrics and admin-only access; audit export), tsc, eslint, Vitest for admin/orgs/components (50 passed). Management screens, access review and the audit viewer pre-date this phase (Phases 2–3); this phase added the dashboard, date filters and CSV export. Not run: full suites, Playwright, CI on this branch. "Active users" counts distinct users with a retrieval in the window, not sign-ins.

## Phase 9 evidence (advanced features)

Run by the assistant: ruff, mypy, 5 insights integration tests plus the answering tests (14 passed together), tsc, eslint, Vitest for insights, answering, retrieval, documents and components. Changed a default as a result: `NEXUS_ANSWER_MIN_BM25_SCORE` 0.5 → 0.1 because BM25 magnitude depends on corpus size and a two-document test corpus fell below 0.5; it needs tuning on a real corpus in Phase 11. Not run: full suites, Playwright, CI on this branch.

## Phase 10 evidence (polish and end-to-end)

Run by the assistant: `pnpm build`, then `playwright test e2e/scenarios.spec.ts e2e/a11y.spec.ts --project=desktop` → 16 passed (4 scenario specs, 11 axe page checks with zero serious/critical violations, 1 four-width overflow check). Not run: the mobile project, `e2e/demo.fullstack.spec.ts` (needs the compose stack), the existing Playwright suites, manual screen-reader testing, dark-theme axe pass.

## Phase 11 evidence (evaluation)

Run by the assistant: `test_golden_v2.py` and `test_evaluation.py` (4 passed), ruff, mypy. Published numbers are in `docs/evaluation-report.md` (BM25 only). Not run: any model-dependent metric, Vitest/tsc after the one-line dataset change in the evaluation screen's API call (type-only impact expected: none).

## Phase 12 evidence (deployment preparation)

Run by the assistant: ruff check/format for `scripts/` (new `smoke.py`, `seed_demo.py`), mypy, four web searches to verify free-tier figures (recorded and dated in `free-tier-constraints.md`). **Not run**: any deployment, `seed_demo.py` or `smoke.py` against a live API, `render.yaml` in Render, Supabase role provisioning or migration against Supabase. The scripts were checked for lint only.

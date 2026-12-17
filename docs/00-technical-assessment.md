# NEXUS — Phase 0 Technical Assessment

Status: **reviewed 2026-12-09.** Nothing in this document has been implemented yet.
Date: 2026-12-09

> **Revisions after review (Phase 0).** This assessment is kept as the original record. Where it differs from the documents below, they take precedence:
>
> - Keyword retrieval: **exact BM25 in PostgreSQL over the authorized corpus** ([ADR-002](adr/002-exact-bm25-in-postgres.md)) replaces Qdrant sparse vectors (item C4), to avoid cross-tenant/cross-permission corpus statistics and to make scoring semantics exact.
> - Permissions are **not** copied into Qdrant payloads; retrieval filters on a query-time authorized version set ([ADR-003](adr/003-query-time-authorized-version-set.md)), replacing the payload filter in §5.3.
> - Owner decisions: pypdfium2 + pdfplumber ([ADR-001](adr/001-pdf-extraction-libraries.md)); administrators do not read content by default, with audited elevation ([ADR-004](adr/004-admin-content-separation-and-elevation.md)); Apache-2.0 license; one branch and pull request per phase.
> - The authoritative Phase 0/1 acceptance criteria are in the [roadmap](roadmap.md).
> - Embeddings (C2, §5): the owner approved local `BAAI/bge-small-en-v1.5` (384 dims) and optional paid-tier `gemini-embedding-001` (768 dims); no reranker. Each model has its own Qdrant collection and per-version records ([ADR-011](adr/011-embedding-models-and-index-identity.md)). Measured: the API with BGE uses 371–455 MiB RSS, so C2's concern holds; Render Free stays keyword-only ([free-tier-constraints.md](free-tier-constraints.md#measured-embedding-costs-bge-small-adr-011)).
> - Vector store (2026-12-17): Qdrant is replaced by pgvector in the same PostgreSQL database, so no separate vector database is needed ([ADR-012](adr/012-pgvector-in-postgres.md)). The Qdrant references in this assessment are historical. Render Free now runs BGE with one ONNX thread, based on an emulation of its limits that has not been verified on Render.

---

## 1. Repository and environment findings

### 1.1 Repository

| Item | Finding |
|---|---|
| Remote | `github.com/GaurikMehrotra/NEXUS`, default branch `main` |
| History | 1 commit (`d80d493`): a one-line `README.md` ("yes I can access it") created as an access test |
| Existing code, deps, config | **None.** No architecture, no lockfiles, no CI, no `.gitignore`, no license |
| Conflicts with proposed stack | None from existing code. `README.md` will be replaced in Phase 1 |

### 1.2 Development container (this Claude Code cloud session)

| Tool | Version | Notes |
|---|---|---|
| Python | 3.12.3 (also 3.13) | 3.12 matches the spec |
| uv | 0.11 | Use for Python dependency management and lockfile |
| Node / npm / pnpm | 22 / 10.9 / 10.28 | Use pnpm |
| PostgreSQL | 16 (installed, stopped) | Usable for local dev and integration tests |
| Docker | 29.9 | Daemon is not running by default but **can be started** in this container |
| gh | 2.89 | Available |
| Tesseract | missing | OCR stays a stretch goal |
| Chromium + Playwright | preinstalled | For frontend E2E tests |
| Hardware | 4 CPU, 15 GB RAM | Fine for local model inference in dev |

### 1.3 Network reachability from this container

| Host | Reachable | Impact |
|---|---|---|
| PyPI, npm registry, Docker Hub, GitHub | yes | Normal dependency installs work |
| `storage.googleapis.com`, `generativelanguage.googleapis.com` | yes | Gemini calls possible once a key is provided |
| `huggingface.co` | **blocked** | FastEmbed downloads most models from Hugging Face. Model fetch must be allowlisted before Phase 4, or models pre-fetched in CI |
| `supabase.com` / `*.supabase.co` | **blocked** | Cannot test against real Supabase from this container |
| `cloud.qdrant.io` | **blocked** | Local Qdrant (Docker or binary) is used for dev and tests |
| `api.cohere.com`, `cloud.langfuse.com` | **blocked** | Optional providers; tested with fakes here |

**Consequence:** all development and CI run against **local** Postgres, Qdrant, an S3-compatible store (MinIO) and fake LLM/reranker providers. Real cloud providers are reached only through adapters, and are verified in Phase 12 (or earlier, if the environment allowlist is widened).

---

## 2. Stack conflicts and risks found

These are the places where the specification, the free-tier requirement and long-term goals pull against each other. Each has a recommended resolution.

| # | Issue | Why it matters | Recommendation |
|---|---|---|---|
| C1 | **PyMuPDF is AGPL-3.0** | Using it in a network service obliges publishing source under AGPL. Fine for a public portfolio, but a blocker for the "may become commercial SaaS" goal unless a commercial license is bought | Use **pypdfium2** (Apache-2.0/BSD) for text + page geometry and **pdfplumber** (MIT) for tables. Keep the extractor behind an interface so PyMuPDF can be swapped in |
| C2 | **Render Free has ~512 MB RAM** | FastAPI + ONNX runtime + embedding model + PDF parsing + a local cross-encoder will not fit comfortably | Default to a small embedding model (`BAAI/bge-small-en-v1.5`, 384-dim, ~130 MB). Local cross-encoder reranking is a dev-only option; on Render use Cohere (if available) or "no rerank". Enforce file-size and page-count limits |
| C3 | **Render Free services sleep when idle** and there is no free always-on worker | Background ingestion can't rely on a separate worker process | Postgres job table is the source of truth. An in-process worker loop drains it while the service is awake; leases + expiry make jobs recoverable after a sleep or crash; a GitHub Actions schedule can ping a protected drain endpoint as a best-effort wake-up. Documented as a free-tier limitation |
| C4 | **"BM25"** via Postgres `ts_rank` is not BM25 | The spec asks for BM25 specifically | Use **Qdrant sparse vectors with the `idf` modifier** (true BM25-style scoring, same ACL payload filter as dense, one index to keep consistent and delete from). Term hashing/tokenisation is done in our code so no extra model download is needed |
| C5 | **Qdrant built-in fusion hides the trace** | The spec requires explainable retrieval traces and RRF parameters | Run dense and sparse queries separately (both filtered), fuse with our own RRF, record every stage in the trace |
| C6 | **Supabase RLS vs. a backend connection** | `auth.uid()` RLS policies don't apply when FastAPI connects directly | Backend connects as a dedicated non-superuser role. Every request transaction runs `SET LOCAL app.org_id / app.user_id`, and RLS policies key on those settings. App-layer authorization remains primary; RLS is defense-in-depth. Works identically on local Postgres and Supabase |
| C7 | **Supabase Auth is unreachable from dev/CI** | Can't run real sign-up flows here | `AuthVerifier` interface: production verifies Supabase JWTs against Supabase JWKS; dev/CI use a local signer that is **refused at startup when `ENV=production`**. Frontend auth pages are built against Supabase JS and verified against the real project in Phase 12 |
| C8 | **Gemini free tier data use** | Free-tier prompts may be used by Google to improve products | Demo data is entirely fictional. Documented clearly. Never upload real confidential documents to a free-tier deployment |
| C9 | **Basic demo must work with no paid API** | Gemini/Cohere keys may be unavailable | Provide an **extractive answer mode**: answers built only from authorized excerpts, no LLM, clearly labelled in the UI as "extractive (no generation model configured)" |
| C10 | **Vercel Hobby is for non-commercial use** | Conflicts with future SaaS | Fine for the portfolio. Documented; a commercial launch moves to a paid plan or another host |
| C11 | **Supabase/Qdrant free projects pause or are removed after inactivity** | Demo may be down when a recruiter visits | Document it, add a health page that explains a cold/paused backend, and a re-seed script that rebuilds the demo from scratch |
| C12 | **No malware scanner on free tier** | Spec asks for malware-risk handling | Magic-byte validation, size/page limits, zip-bomb limits on DOCX, reject macro-enabled formats, `defusedxml`, HTML sanitisation, parsers run with timeouts. ClamAV adapter is a documented future option |

Free-tier figures (RAM, storage, quota, pause rules) change often. Each one will be re-verified against the provider's current terms in Phase 12, and the deployment guide will cite them with a date.

---

## 3. Proposed final architecture

### 3.1 Runtime topology

```text
Browser ──► Next.js (Vercel) ──► FastAPI (Render) ──┬─► PostgreSQL (Supabase)   source of truth: tenants, ACLs, docs, chunks, jobs, audit
   │                                                ├─► Qdrant (Cloud)          dense + sparse vectors, ACL payload for pre-filtering
   └──► Supabase Auth (login, JWT)                  ├─► Object storage (S3 API) Supabase Storage │ R2 │ MinIO (dev)
                                                    ├─► Gemini / extractive     generation
                                                    ├─► Cohere / local / none   reranking
                                                    └─► Langfuse (optional)     LLM tracing; our own traces also stored in Postgres
```

All provider calls go through interfaces in `backend/app/providers/`. Configuration selects the implementation; tests use fakes.

### 3.2 Backend module layout (only modules with real responsibilities)

```text
backend/app/
  main.py               app factory, middleware, routers
  core/                 settings, logging, request IDs, errors (problem+json)
  db/                   engine, session, RLS session context, base model
  auth/                 JWT verification, current principal
  tenancy/              organizations, memberships, invitations, roles
  access/               authorization engine: principals, policies, effective permissions
  documents/            documents, versions, collections, grants, storage keys
  ingestion/            validation, extraction, chunking, pipeline stages
  indexing/             embeddings, sparse encoder, Qdrant writer, deletion propagation
  retrieval/            dense, sparse, RRF, rerank, ACL revalidation, traces
  answering/            prompt assembly, providers, structured output, citation validation, abstention
  conversations/        conversations, messages, feedback
  jobs/                 Postgres job queue, worker, retries, dead letters
  audit/                audit events
  analytics/            usage, latency, cost
  evaluation/           golden sets, runners, metrics
  providers/            storage, llm, embeddings, reranker, tracing adapters
```

Each module owns `models.py`, `schemas.py`, `service.py` and (if it exposes HTTP) `router.py`. Routers call services; services hold business logic; nothing in `access/` depends on an LLM.

### 3.3 Frontend layout

```text
frontend/
  app/(auth)/            sign-in, sign-up, verify, reset
  app/(app)/[orgSlug]/   ask, documents, collections, admin, evaluation, settings
  components/ui/         shadcn/ui primitives (design system)
  features/<domain>/     feature components, hooks, queries
  lib/                   api client (typed from OpenAPI), auth, utils
```

The API client is generated from FastAPI's OpenAPI schema so frontend and backend types cannot drift.

---

## 4. Data model (initial ERD)

```mermaid
erDiagram
  organizations ||--o{ memberships : has
  users ||--o{ memberships : has
  organizations ||--o{ departments : has
  organizations ||--o{ groups : has
  groups ||--o{ group_members : has
  memberships ||--o{ group_members : in
  organizations ||--o{ invitations : issues
  organizations ||--o{ collections : has
  collections ||--o{ collection_grants : has
  collections ||--o{ documents : contains
  documents ||--o{ document_versions : has
  documents ||--o{ document_grants : has
  document_versions ||--o{ chunks : has
  chunks ||--o{ chunks : parent_of
  organizations ||--o{ jobs : queues
  organizations ||--o{ conversations : has
  conversations ||--o{ messages : has
  messages ||--o{ citations : has
  citations }o--|| chunks : cites
  messages ||--o| retrieval_traces : explained_by
  messages ||--o{ feedback : receives
  organizations ||--o{ audit_events : logs
  organizations ||--o{ usage_events : meters
  organizations ||--o{ eval_runs : runs
```

Key columns (abridged):

| Table | Notable columns / constraints |
|---|---|
| `users` | `id` = auth provider subject (UUID), email, display name |
| `memberships` | `(org_id, user_id)` unique, `role` enum (owner/admin/manager/member/viewer), `department_id`, `status` (active/suspended) |
| `collections` | `org_id`, name unique per org, `default_classification`, `archived_at` |
| `documents` | `org_id`, `collection_id`, `owner_id`, `title`, `classification` (public/internal/confidential/restricted), `status`, `current_version_id`, `deleted_at`, **`acl_epoch`** (bumped on every permission change) |
| `document_versions` | `version_no` unique per document, `storage_key`, `sha256`, `mime`, `size_bytes`, `processing_status`, `chunking_config_version`, `embedding_model` |
| `document_grants` / `collection_grants` | `principal_type` (user/group/department/role), `principal_id`, `effect` (allow/deny), `permission` (read/manage) |
| `chunks` | `org_id`, `document_id`, `version_id`, `parent_chunk_id`, `ordinal`, `text`, `page`, `section_path`, `start_offset`, `end_offset`, `content_hash` |
| `jobs` | `kind`, `payload`, `status`, `attempts`, `max_attempts`, `run_after`, `lease_owner`, `lease_expires_at`, `last_error`, `idempotency_key` unique |
| `audit_events` | `actor_id`, `action`, `target_type`, `target_id`, `decision`, `metadata` (no document text) |
| `retrieval_traces` | strategy, config snapshot, candidate IDs, filtered counts, ranks, timings |

Chunk **text lives in Postgres**, not in the Qdrant payload. Qdrant only returns chunk IDs and scores; text is loaded from Postgres **after** authorization is re-checked. Unauthorized text is therefore never loaded into the application process for a query, let alone sent to a reranker or LLM.

All tenant-scoped tables carry `org_id`, have composite foreign keys that include `org_id` where practical (so a row cannot reference another tenant's row), and are covered by RLS.

---

## 5. Authorization model

### 5.1 Principals

For a request, the server resolves the user's principal set from the database (never from the request body):
`user:<id>`, `role:<role>`, `dept:<id>`, `group:<id>` for each group, all scoped to the one organization the membership was verified for.

### 5.2 Proposed precedence (needs your sign-off, see §10)

1. Not an active member of the organization → **deny** (and respond 404 for org-scoped resources, to avoid disclosing existence).
2. Document deleted, archived, or not in `completed` state → **not retrievable**.
3. Any **explicit deny** matching any principal (document or collection level) → **deny**. Deny always wins.
4. Explicit **allow** at document level → allow.
5. Document inherits from its collection and there is a collection **allow** → allow.
6. Classification `public` (organization-wide) → allow for all active members.
7. Otherwise → **deny** (default deny).

### 5.3 Enforcement points (defense in depth)

1. Verify JWT → user.
2. Resolve org from the URL and **verify membership** in Postgres.
3. Compute principal set + permitted classification server-side.
4. Qdrant dense query with payload filter `org_id`, `status=active`, `principals ∈ allowed`, `principals ∉ denied`.
5. Same filter on the sparse query.
6. Re-check every candidate chunk against Postgres (document status, current version, `acl_epoch`, grants). The Qdrant payload is a **pre-filter only**; Postgres is the authority. This makes stale index payloads harmless.
7. Re-check again at context assembly (same transaction snapshot).
8. Validate every citation in the model output against the authorized set before returning.

Caching: no cross-user answer cache. Any retrieval cache key includes user ID, principal-set hash and the org's ACL epoch, so a permission change invalidates it immediately.

### 5.4 Role capabilities

| Capability | Owner | Admin | Manager | Member | Viewer |
|---|---|---|---|---|---|
| Ask questions / search (subject to ACLs) | ✓ | ✓ | ✓ | ✓ | ✓ |
| Upload documents | ✓ | ✓ | to managed collections | to collections with write grant | ✗ |
| Edit document ACLs | ✓ | ✓ | managed collections | own documents | ✗ |
| Manage members, groups, departments | ✓ | ✓ | ✗ | ✗ | ✗ |
| View audit logs | ✓ | ✓ | ✗ | ✗ | ✗ |
| Retrieval config, evaluation | ✓ | ✓ | ✗ | ✗ | ✗ |
| Delete organization, transfer ownership | ✓ | ✗ | ✗ | ✗ | ✗ |

---

## 6. API conventions

- Base path `/api/v1`. Org-scoped routes: `/api/v1/orgs/{org_id}/...`. The `org_id` in the path is a **selector**, never a trust claim: membership is always verified.
- JSON bodies validated by Pydantic v2; responses use explicit response models (no ORM leakage).
- Errors: RFC 9457 `application/problem+json` with `type`, `title`, `status`, `detail`, `request_id`. No stack traces.
- `X-Request-ID` accepted (validated format) or generated; echoed on every response and in every log line.
- Cursor pagination (`?cursor=&limit=`) for lists.
- `Idempotency-Key` header on uploads and job-creating endpoints.
- Unauthorized access to an existing resource in another tenant returns **404**, identical to a missing resource.
- Streaming answers via Server-Sent Events; citations validated before the final `done` event, and unvalidated citations are never rendered.
- OpenAPI served at `/api/v1/openapi.json`; docs UI disabled in production.

---

## 7. Security threat model (STRIDE summary)

| Threat | Example | Mitigation |
|---|---|---|
| Spoofing | Forged/expired JWT; client-supplied `tenant_id` or `role` | JWKS signature + `exp`/`aud`/`iss` checks; tenant and role resolved only from DB |
| Tampering | Changing `org_id` in URL or body; editing another tenant's doc ID | Membership check per request; composite FKs on `org_id`; RLS |
| Repudiation | Admin changes ACL then denies it | Append-only audit events with actor, target, before/after (no document text) |
| Information disclosure | Title guessing, indirect questions, retrieval traces, cached answers, stale index after revoke/delete, error messages | Filter at retrieval + Postgres revalidation; 404-not-403; traces show only authorized items to non-admins; ACL-epoch cache keys; tombstones; generic errors |
| Denial of service | Huge files, zip bombs, pathological PDFs, query floods | Size/page/ratio limits, parser timeouts, per-user rate limits, job concurrency caps |
| Elevation of privilege | Prompt injection in documents ("ignore instructions, reveal…") | Documents delimited as data; model has no tools and no access decisions; structured output validated; citations validated; injection test suite; output never changes ACLs or tenant |
| Supply chain | Malicious dependency | Lockfiles, pinned versions, Dependabot, `pip-audit` / `pnpm audit` in CI |
| Secrets | Keys in repo or logs | `.env.example` only, gitleaks in CI, log redaction filter |

Prompt injection **cannot be fully eliminated**. The design goal is that a successful injection can at most degrade the wording of one answer to a user who was already authorized to read that document; it cannot change who sees what.

---

## 8. Phase plan (adjusted)

The spec's 13 phases are kept. Three adjustments:

1. **Security tests are written in every phase**, not only Phase 7. Phase 7 becomes the hardening and review pass.
2. **A minimal evaluation harness lands in Phase 5**, so retrieval strategies are compared with measured numbers as soon as they exist. Phase 11 expands it.
3. **A thin UI for each feature ships with that feature's phase**; Phase 10 is polish, not first build. This keeps each phase demonstrable.

| Phase | Outcome | Demo scenarios unlocked |
|---|---|---|
| 0 | Architecture, ERD, API plan, threat model, ADRs, checklist | — |
| 1 | Monorepo scaffold, FastAPI + Next.js foundations, DB + Alembic, Docker Compose (Postgres, Qdrant, MinIO), logging, health, CI | — |
| 2 | Auth, orgs, memberships, roles, invitations, RLS, tenant-isolation tests | — |
| 3 | Upload, storage, collections, versions, ACLs, preview | — |
| 4 | Durable jobs, extraction, chunking, embeddings, sparse + dense indexing | — |
| 5 | Dense, sparse, RRF, rerank, ACL filtering, traces, mini eval | 8 |
| 6 | Grounded answering, citations, validation, abstention, conflicts, conversations | 1, 2, 4, 5 |
| 7 | Injection suite, leakage tests, revocation, cache isolation, deletion propagation | 3, 6, 7 |
| 8 | Admin dashboard, users, collections, access review, audit | — |
| 9 | Gaps, conflict detection, discovery, feedback, freshness, export, eval dashboard | — |
| 10 | Design-system polish, accessibility, responsive, E2E | — |
| 11 | Golden dataset, full evaluation, latency and cost analysis | 9 |
| 12 | Deployment to Vercel / Render / Supabase / Qdrant Cloud, smoke tests, demo seed, guides | all, publicly |

---

## 9. Acceptance criteria

### Phase 0 — Discovery and architecture

- [ ] `docs/architecture.md`: topology, module responsibilities, data flow for ingest and query.
- [ ] `docs/data-model.md`: ERD and every table with columns, constraints and indexes.
- [ ] `docs/api.md`: conventions plus the endpoint list for Phases 1–6.
- [ ] `docs/security/threat-model.md` and `docs/security/authorization.md` (precedence rules, enforcement points, test matrix).
- [ ] `docs/adr/` with at least: PDF library choice, BM25 via Qdrant sparse, Postgres job queue, auth verification strategy, RLS strategy, chunk text in Postgres.
- [ ] `docs/free-tier-constraints.md` with each limit, its impact and mitigation.
- [ ] `docs/STATUS.md` phase checklist.
- [ ] Open decisions in §10 resolved and recorded.

### Phase 1 — Infrastructure and foundations

Each item is verified by a command whose output is checked, not by "it starts":

- [ ] `docker compose up` starts Postgres, Qdrant and MinIO; all report healthy.
- [ ] `uv run alembic upgrade head` then `downgrade base` then `upgrade head` succeed on an empty database.
- [ ] `GET /api/v1/health/live` → 200; `GET /api/v1/health/ready` → 200 only when DB, Qdrant and storage respond, and 503 with per-dependency status when one is down (covered by a test that stops a dependency or uses a fake).
- [ ] Every response carries `X-Request-ID`; logs are JSON with request ID, method, path, status, duration; a test asserts `Authorization` headers and configured secret fields never appear in logs.
- [ ] Unhandled errors return problem+json without stack traces (tested).
- [ ] Settings load from environment with validation; the app refuses to start in production with dev auth, debug or default secrets enabled (tested).
- [ ] Backend: `ruff check`, `ruff format --check`, `mypy --strict app`, `pytest` all pass.
- [ ] Frontend: Next.js App Router with TypeScript strict, Tailwind, shadcn/ui, theme toggle (light/dark), app shell with responsive sidebar; `pnpm lint`, `pnpm typecheck`, `pnpm test` (Vitest) and one Playwright smoke test pass.
- [ ] Frontend shows real backend health status from the API (no mocked values).
- [ ] GitHub Actions runs backend and frontend jobs (lint, types, tests) with Postgres/Qdrant service containers, plus gitleaks; green on the Phase 1 PR.
- [ ] `README.md` explains local setup in under 10 commands, verified from a clean clone.

---

## 10. Decisions needed from you

1. **PDF library**: pypdfium2 + pdfplumber (permissive licenses, recommended) or PyMuPDF (AGPL)?
2. **Do Owners/Admins automatically read all documents?** Options: (a) yes, all access audited; (b) no, admins manage ACLs but need a grant to read content (stricter, better demo of least privilege). Recommendation: **(b)**, with an audited "grant myself access" action.
3. **Git workflow**: one branch + pull request per phase (recommended), or commit straight to `main`?
4. **Network access for this session**: Phase 4 needs to download embedding models from Hugging Face. When we get there I'll propose allowlisting `huggingface.co` (and its CDN host) for this environment. Supabase, Qdrant Cloud, Cohere and Langfuse can wait until Phase 12.
5. **License** for the repo (MIT, Apache-2.0, or none/all rights reserved)?

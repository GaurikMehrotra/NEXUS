# NEXUS Architecture

Status: **Phase 0 — approved design, not yet implemented.**
Related: [data model](data-model.md) · [API](api.md) · [authorization](security/authorization.md) · [threat model](security/threat-model.md) · [ADRs](adr/README.md) · [roadmap](roadmap.md)

---

## 1. Purpose and principles

NEXUS answers employee questions from an organization's documents, with exact citations, without ever showing a user content they are not authorized to read.

Design principles, in priority order:

1. **Authorization is deterministic and lives in PostgreSQL.** No LLM, reranker, vector index or frontend makes an access decision.
2. **Evidence before eloquence.** Every factual statement must map to a validated passage. When evidence is missing, weak or contradictory, NEXUS abstains.
3. **Documents are untrusted input** — as files (parsers, sizes, formats) and as text (prompt injection).
4. **Consistency over freshness.** A partially processed version is never visible. A deleted or revoked document disappears from retrieval immediately, even if physical cleanup is still running.
5. **Replaceable infrastructure.** Every external service sits behind an adapter. The full product runs locally with Docker and no paid services.
6. **Measured, not claimed.** Retrieval and answer quality, leakage, latency and cost are measured by an evaluation harness. The UI never shows invented numbers.

---

## 2. System context

```mermaid
flowchart LR
  U[Employee / Admin<br/>browser] -->|HTTPS| FE[Next.js frontend]
  U -->|sign-in, reset, verify| AUTH[Supabase Auth]
  FE -->|REST + SSE, Bearer JWT| API[FastAPI backend]
  API -->|verify JWT via JWKS| AUTH
  API -->|SQL, RLS session context;<br/>BM25 and pgvector search| PG[(PostgreSQL + pgvector<br/>source of truth)]
  API -->|S3 API, private bucket| OS[(Object storage)]
  API -->|optional| LLM[Generation provider<br/>Gemini or local]
  API -->|optional| RR[Reranker<br/>Cohere, local or none]
  API -->|optional| LF[Langfuse tracing]
  GHA[GitHub Actions schedule] -.->|best-effort wake / drain jobs| API
```

| Component | Local (Docker) | Free-tier deployment | Replaceable by |
|---|---|---|---|
| Frontend | `next dev` | Vercel Hobby | any Node host |
| Backend + in-process worker | container | Render Free web service | any container host; separate worker process |
| PostgreSQL + pgvector (relational data, keyword index, vector index) | `pgvector/pgvector:0.8.1-pg17` | Supabase Free (one instance; pgvector in schema `extensions`) | any PostgreSQL ≥ 15 with pgvector ([ADR-012](adr/012-pgvector-in-postgres.md)) |
| Auth | local dev signer (non-production only) | Supabase Auth | any OIDC provider (JWKS) |
| Object storage | Versity Gateway `versity/versitygw:v1.12.0` (Apache-2.0) | Supabase Storage (S3 API) | Cloudflare R2, AWS S3 |
| Embeddings | `BAAI/bge-small-en-v1.5` via FastEmbed (local ONNX, pinned and verified, in the image) | BGE in the Render Free container with one inference thread (emulated at 512 MB / 0.1 CPU: 359 MiB peak; not yet measured on Render); `none` (keyword-only) if it does not fit | one model per provider; every vector row carries its model identity ([ADR-011](adr/011-embedding-models-and-index-identity.md), [ADR-012](adr/012-pgvector-in-postgres.md)) |
| Generation | fake / local / Gemini | Gemini free tier, or evidence-only mode | any `Generator` |
| Reranking | none / local cross-encoder | none or Cohere trial | any `Reranker` |
| Tracing | no-op | Langfuse Hobby | any `Tracer` |

---

## 3. Backend modules

One Python package, `backend/app`, split by domain. A module is created only when the phase that needs it begins.

| Module | Responsibility | Depends on |
|---|---|---|
| `core` | settings, JSON logging, request IDs, problem+json errors, time/ID utilities | — |
| `db` | async engine, sessions, transaction helper that sets RLS context, base model | core |
| `auth` | verify bearer JWT, map subject to `users` row, `CurrentUser` dependency | core, db |
| `tenancy` | organizations, memberships, departments, groups, invitations | db, auth, audit |
| `access` | **authorization engine**: principals, grants, elevations, decisions, authorized-version set | db, tenancy, audit |
| `documents` | collections, documents, versions, upload validation, storage keys, lifecycle | db, access, providers.storage, jobs, audit |
| `ingestion` | extraction (PDF/DOCX/HTML/MD/CSV), structure, chunking, pipeline stages | providers, documents |
| `indexing` | BM25 postings, dense embeddings, pgvector writes, verification, purge | db, providers |
| `retrieval` | dense search, BM25 search, RRF, reranking, revalidation, traces | access, indexing, providers |
| `answering` | context assembly, prompts, generation, structured output, citation validation, abstention, evidence-only mode | retrieval, access, providers |
| `conversations` | conversations, messages, history redaction, feedback | answering, access |
| `jobs` | Postgres queue, worker loop, leases, retries, dead letters | db |
| `audit` | append-only audit events | db |
| `analytics` | usage, latency, token and cost records and aggregates | db |
| `evaluation` | golden datasets, runners, retrieval/answer/security metrics | retrieval, answering |
| `providers` | adapters: storage, embedder, reranker, generator, tracer | core |

Inside a module: `models.py` (SQLAlchemy), `schemas.py` (Pydantic API models), `service.py` (business logic), `router.py` (thin HTTP layer), `repository.py` only where queries are complex enough to deserve it. Routers never contain business logic. `access` never imports `answering`, `retrieval` or any provider: authorization cannot depend on AI components.

---

## 4. Key flows

### 4.1 Upload and ingestion

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant API as FastAPI
  participant PG as PostgreSQL
  participant S as Object storage
  participant W as Worker (in-process)
  C->>API: POST /documents (multipart, Idempotency-Key)
  API->>API: authn, membership, contribute permission
  API->>API: size limit, magic bytes, format allow-list, SHA-256
  API->>S: put object (key = org/doc/version, never the filename)
  API->>PG: tx: document + version(status=queued) + job + audit event
  API-->>C: 202 {document_id, version_id, status: queued}
  W->>PG: claim job (FOR UPDATE SKIP LOCKED, lease)
  W->>S: get object
  W->>W: extract → structure → chunk (status updates per stage)
  W->>PG: chunks + BM25 postings (one tx, idempotent by version)
  W->>W: embed chunks
  W->>PG: replace the version's vectors for the model (nexus.chunk_embeddings)
  W->>PG: verify vector count = chunk count
  W->>PG: tx: version completed, document.current_version_id = version, audit
```

- A version becomes retrievable **only** at the final transaction that sets `current_version_id`. Until then, older versions (if any) keep serving.
- Every stage is idempotent: chunk IDs are `uuid5(version_id, chunking_config, ordinal)`, postings and vectors are replaced per version (vector rows are keyed by chunk ID and model).
- Failures record a safe error code per stage; retries resume from the failed stage. After `max_attempts` the job is dead-lettered and the version is `failed` with a retry action in the UI.

### 4.2 Question answering

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant API as FastAPI
  participant AC as access (Postgres)
  participant R as retrieval
  participant RR as Reranker
  participant G as Generator
  C->>API: POST /conversations/{id}/messages
  API->>AC: resolve membership, principals
  AC-->>API: authorized version set V (current, completed, readable)
  par dense
    R->>AC: exact cosine search (pgvector) over vectors of V
  and keyword
    R->>AC: exact BM25 over chunks of V (SQL)
  end
  R->>R: RRF fusion
  R->>AC: revalidate candidates (V still valid, same snapshot)
  R->>AC: load chunk text for authorized candidates only
  R->>RR: rerank authorized passages (optional)
  API->>API: sufficiency check → abstain? evidence-only?
  API->>G: system policy + delimited passages + question
  G-->>API: structured JSON (statements, kinds, passage refs, quotes)
  API->>API: validate schema, citations, quotes, then downgrade or abstain
  API->>AC: final citation access check
  API-->>C: answer + validated citations + excerpts (SSE)
```

The authorized version set `V` is computed once per request from PostgreSQL. It is the only input that decides what can be searched. See [authorization](security/authorization.md) for its definition and [ADR-003](adr/003-query-time-authorized-version-set.md) for why the dense filter is derived from it per query.

### 4.3 Deletion and revocation

- **Revocation** (grant removed, membership suspended, group change) commits in one transaction and bumps `organizations.acl_epoch`. The next request computes a new `V`. No index has to change, because vector rows and postings do not carry permissions.
- **Archive** sets `lifecycle_status = archived`: excluded from `V` immediately, indexes kept, restorable.
- **Permanent deletion** sets `lifecycle_status = deleting` (a tombstone; excluded from `V` immediately) and enqueues a purge job: delete the document's vectors (every model), delete chunks and postings, delete storage objects for all versions, verify each, then mark `deleted`. Failures retry and appear in the jobs view.
- Conversation history re-checks cited versions on every read. An answer whose sources are no longer readable is **redacted**, and redacted turns are never fed back into follow-up context.

---

## 5. Retrieval design

| Strategy | Mechanism | Notes |
|---|---|---|
| `dense` | Exact cosine search in PostgreSQL (pgvector) over the active model's vectors, filter `org_id` + `version_id ∈ V` ([ADR-012](adr/012-pgvector-in-postgres.md)) | runs only if every version in `V` has a `version_embeddings` row for the active model; otherwise, or if the model fails, keyword retrieval with an explicit `degraded` report ([ADR-011](adr/011-embedding-models-and-index-identity.md)) |
| `bm25` | **Exact Okapi BM25 computed in PostgreSQL over the chunks of `V`** (term statistics from the authorized corpus only) | see [ADR-002](adr/002-exact-bm25-in-postgres.md) for formula and semantics |
| `hybrid` | Reciprocal Rank Fusion of `dense` and `bm25`: `score(d) = Σ 1/(k + rank_i(d))`, default `k = 60` | implemented in application code so every rank is traceable |
| `hybrid_rerank` | `hybrid`, then rerank top-N authorized passages | reranker sees only authorized text; **no reranker is approved**, so this returns 409 |

Configurable per organization (admins) and per request in evaluation: `top_k`, `candidates_per_retriever`, `rrf_k`, `min_dense_score`, `min_bm25_score`, `rerank_top_n`, `min_rerank_score`, BM25 `k1`/`b`, strategy, embedding model (read-only once indexed).

Every query writes a **retrieval trace**: strategy, config snapshot, candidate chunk IDs with per-retriever rank and score, fusion rank, rerank score, which candidates were dropped and why (`below_threshold`, `revalidation_failed`, `duplicate`), which passages reached generation, and timings. Traces hold IDs and numbers, never passage text. A trace is shown only to its requester (restricted to items they can still read) or to admins via an audited view that still hides content they cannot read.

---

## 6. Answer design

Three explicit **answer modes**, always visible in the UI:

| Mode | When | What the user sees |
|---|---|---|
| `generated` | an LLM provider is configured and evidence is sufficient | AI answer, every statement labelled *fact* (directly supported) or *inference* (reasoned from cited facts), conflicts called out, inline citations |
| `evidence_only` | no LLM configured (or the provider is unavailable) | **"Evidence only — no AI-generated answer"**; ranked authorized excerpts with citations; no synthesized prose |
| `abstained` | no or insufficient evidence, unresolved conflict, or citation validation failed | a fixed abstention message plus a reason category; never mentions inaccessible documents |

Citations are validated server-side: the model may only reference passage markers that the server assigned to authorized passages, and each cited quote must be found verbatim (after whitespace normalization) in that passage. Unverifiable statements are dropped or downgraded; if too much is dropped, the answer becomes `abstained`. See [ADR-009](adr/009-answer-modes-and-citation-validation.md).

---

## 7. Data stores and what they hold

| Store | Holds | Authoritative for |
|---|---|---|
| PostgreSQL (schema `nexus`) | tenants, users, memberships, grants, elevations, documents, versions, **chunk text and provenance**, BM25 postings, jobs, conversations, traces, audit, usage, evaluation | everything except binary files |
| `nexus.chunk_embeddings` (pgvector, same database) | chunk ID, model identity key, vector, `{org_id, document_id, version_id}`; no text | nothing; a rebuildable index (`embed_version` jobs re-embed from chunk text) |
| Object storage (private bucket) | original uploaded files at `org/{org_id}/doc/{doc_id}/ver/{version_id}` | file bytes (checksum in Postgres) |

Vectors and BM25 postings can be rebuilt from chunk text and object storage at any time (`reindex` and `embed_version` jobs).

---

## 8. Background jobs

PostgreSQL table `jobs`, claimed with `SELECT … FOR UPDATE SKIP LOCKED`, a lease (`lease_owner`, `lease_expires_at`) renewed by heartbeat, exponential backoff with jitter, `max_attempts`, dead-letter status, and an idempotency key unique per logical operation. Job creation happens **in the same transaction** as the state change that needs it (no lost jobs, no orphan jobs).

The worker interface (`JobQueue.enqueue / claim / complete / fail / heartbeat`) is independent of PostgreSQL so a Redis/Celery or Dramatiq implementation can replace it. On Render Free the worker runs inside the web process while it is awake; expired leases are reclaimed on the next wake. See [ADR-005](adr/005-postgres-job-queue.md).

---

## 9. Observability

- JSON logs (structlog) with `request_id`, `org_id`, `user_id`, route, status, duration; redaction filter for tokens, secrets, and document text.
- `GET /api/v1/health/live` (process) and `/health/ready` (database, vector index (pgvector extension and table), storage; providers reported but non-fatal).
- Per-request timings: auth, authorization, dense, BM25, fusion, rerank, generation, validation.
- `usage_events`: provider, model, tokens, unit cost, estimated cost, latency. Costs use a versioned price table, and free-tier usage is recorded as $0 with the would-be list price shown separately.
- Langfuse is optional; NEXUS's own traces in PostgreSQL drive every dashboard, so dashboards work without it.

---

## 10. Frontend architecture

- Next.js App Router, TypeScript strict. Route groups: `(auth)` for sign-in/up, verify, reset; `(app)/[orgSlug]/…` for ask, documents, collections, admin, evaluation, settings.
- Server state via TanStack Query; API client and types generated from the backend OpenAPI schema.
- Design system: shadcn/ui on Radix primitives, Tailwind tokens (CSS variables for light/dark), Lucide icons, Framer Motion for restrained transitions, Recharts for charts, TanStack Table for data grids.
- The frontend hides controls the user can't use, purely as a convenience; the backend enforces every rule.
- Unimplemented features are rendered as clearly marked "Not available yet" states, never as working-looking controls.

---

## 11. Repository layout (target)

```text
NEXUS/
  backend/            FastAPI app, Alembic, tests (unit, integration, security, evaluation)
  frontend/           Next.js app, Vitest, Playwright
  infrastructure/     docker compose, deployment configs
  docs/               architecture, data model, API, security, ADRs, roadmap, licensing
  .github/workflows/  CI
  LICENSE  NOTICE  README.md  .env.example
```

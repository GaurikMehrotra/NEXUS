# NEXUS Data Model

Status: **Phase 0 — approved design, not yet implemented.** Tables are created by Alembic migrations in the phase listed. Column lists are the planned shape; minor additions during implementation are recorded in migrations and in this file.

---

## 1. Conventions

- PostgreSQL ≥ 15, application schema **`nexus`** (never `public`; on Supabase this schema is **not** exposed through the auto-generated Data API — see [ADR-007](adr/007-rls-and-database-roles.md)).
- Primary keys: `uuid` (UUIDv7 generated in the application for index locality), except `audit_events.id` (`bigint` identity).
- Every tenant-scoped table has `org_id uuid not null` and a composite unique key `(org_id, id)`. Child tables reference parents with **composite foreign keys `(org_id, parent_id)`**, so a row can never point at another tenant's row, even through a bug.
- Timestamps: `timestamptz`, `created_at default now()`, `updated_at` maintained by the application.
- Enums: PostgreSQL enum types prefixed by table domain (e.g. `org_role`).
- Soft-deletion only where the spec requires restore; otherwise rows are hard-deleted and the deletion is audited.
- RLS enabled and **forced** on every tenant-scoped table: `USING (org_id = nexus.current_org_id())`.

---

## 2. Entity-relationship diagram

```mermaid
erDiagram
  users ||--o{ memberships : "belongs via"
  organizations ||--o{ memberships : has
  organizations ||--o{ departments : has
  departments ||--o{ memberships : "assigned to"
  organizations ||--o{ groups : has
  groups ||--o{ group_members : has
  memberships ||--o{ group_members : "member of"
  organizations ||--o{ invitations : issues

  organizations ||--o{ collections : has
  collections ||--o{ documents : contains
  documents ||--o{ document_versions : "has versions"
  documents |o--o| document_versions : "current version"
  collections ||--o{ access_grants : "ACL"
  documents ||--o{ access_grants : "ACL"
  organizations ||--o{ access_elevations : records

  document_versions ||--o{ chunks : "split into"
  chunks |o--o{ chunks : "parent of"
  chunks ||--o{ chunk_terms : "BM25 postings"
  document_versions ||--o{ pipeline_stage_runs : "processed by"
  organizations ||--o{ jobs : queues

  organizations ||--o{ conversations : has
  conversations ||--o{ messages : contains
  messages ||--o{ message_citations : cites
  chunks ||--o{ message_citations : "cited by"
  messages |o--o| retrieval_traces : "explained by"
  messages ||--o{ feedback : receives

  organizations ||--o{ retrieval_configs : configures
  organizations ||--o{ audit_events : logs
  organizations ||--o{ usage_events : meters
  organizations ||--o{ eval_datasets : owns
  eval_datasets ||--o{ eval_cases : contains
  eval_datasets ||--o{ eval_runs : "evaluated by"
  eval_runs ||--o{ eval_results : produces
```

---

## 3. Tables

### 3.1 Identity and tenancy (Phase 2)

**`users`** — one row per authenticated person (not tenant-scoped).

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK; equals auth provider `sub` |
| email | text | not null, unique; stored lowercase (CHECK `email = lower(email)`), the application lowercases on input |
| display_name | text | not null, 1–120 chars |
| avatar_url | text | null |
| created_at, updated_at, last_seen_at | timestamptz | |

RLS: a user sees their own row and the rows of co-members of the current organization; only their own row can be inserted or updated. (Phase 2 implements this as a row policy rather than a view; the API decides which fields to return.)

**`organizations`**

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| slug | text | unique, `^[a-z0-9](-?[a-z0-9]){2,39}$` (lowercase only, so no case-insensitive type is needed) |
| name | text | not null |
| acl_epoch | bigint | not null default 0; bumped on any access-affecting change |
| settings | jsonb | validated by Pydantic; no secrets |
| created_by | uuid | FK users |
| created_at, updated_at | timestamptz | |

**`memberships`**

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK; unique `(org_id, id)` |
| org_id | uuid | FK organizations |
| user_id | uuid | FK users; unique `(org_id, user_id)` |
| role | `org_role` | owner, admin, manager, member, viewer |
| department_id | uuid | null; FK `(org_id, department_id)` → departments |
| status | `membership_status` | active, suspended |
| created_at, updated_at | timestamptz | |

Partial unique/trigger rule: every organization keeps **at least one active owner** (enforced in the service and by a deferred constraint trigger).
Indexes: `(user_id)` for "my organizations".

**`departments`** — `id, org_id, name` · unique `(org_id, lower(name))`.

**`groups`** — `id, org_id, name, description` · unique `(org_id, lower(name))`.

**`group_members`** — `org_id, group_id, membership_id` · PK `(group_id, membership_id)` · FKs `(org_id, group_id)`, `(org_id, membership_id)` · index `(org_id, membership_id)`.

**`invitations`**

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| org_id | uuid | FK |
| email | text | not null, lowercase |
| role | `org_role` | cannot be `owner` |
| department_id | uuid | null |
| token_hash | bytea | unique; SHA-256 of a 256-bit random token (token itself never stored) |
| invited_by | uuid | FK users |
| expires_at | timestamptz | ≤ 7 days after creation |
| accepted_at, revoked_at | timestamptz | null |

Partial unique `(org_id, email) WHERE accepted_at IS NULL AND revoked_at IS NULL`.

### 3.2 Content and access (Phase 3)

**`collections`**

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK; unique `(org_id, id)` |
| org_id | uuid | FK |
| name | text | unique `(org_id, lower(name)) WHERE archived_at IS NULL` |
| description | text | ≤ 2000 chars |
| default_classification | `classification` | public, internal, confidential, restricted |
| created_by | uuid | FK users |
| archived_at | timestamptz | null |

**`documents`**

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK; unique `(org_id, id)` |
| org_id | uuid | FK |
| collection_id | uuid | FK `(org_id, collection_id)` |
| owner_user_id | uuid | FK users (must be a member; checked in service) |
| title | text | 1–300 chars |
| classification | `classification` | not null |
| inherit_collection_acl | boolean | default true |
| tags | text[] | ≤ 20 tags, each ≤ 40 chars |
| lifecycle_status | `document_lifecycle` | active, archived, deleting, deleted |
| current_version_id | uuid | null; FK `(org_id, current_version_id)` → document_versions, **deferrable** |
| created_at, updated_at, archived_at, deleted_at | timestamptz | |

Indexes: `(org_id, collection_id)`, `(org_id, lifecycle_status)`, GIN on `tags`, trigram on `title` (admin search).
Check: `current_version_id` may be set only to a version of the same document (enforced by trigger).

**`document_versions`**

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK; unique `(org_id, id)` |
| org_id, document_id | uuid | FK `(org_id, document_id)` |
| version_no | integer | unique `(document_id, version_no)`, > 0 |
| storage_key | text | not null; server-generated, never from filename |
| original_filename | text | display only; sanitized, ≤ 255 chars |
| detected_format | `doc_format` | pdf, docx, html, markdown, csv |
| detected_mime | text | from magic bytes, not from client |
| size_bytes | bigint | > 0, ≤ configured max |
| sha256 | bytea | 32 bytes; index `(org_id, sha256)` for duplicate detection |
| processing_status | `processing_status` | uploaded, queued, extracting, chunking, embedding, indexing, verifying, completed, partially_processed, failed |
| error_code | text | safe, enumerated codes only |
| page_count | integer | null |
| extraction_meta | jsonb | parser versions, warnings, table count; no content |
| chunking_config | jsonb | snapshot of parameters + config version |
| embedding_model | text | model name of the provider that last embedded the version; the authoritative per-model record is `version_embeddings` |
| uploaded_by | uuid | FK users |
| created_at, completed_at | timestamptz | |

`partially_processed`: some pages/sections failed extraction but the remainder is indexed; the version is retrievable only if an admin accepts it (default: not retrievable).

**`access_grants`** — collection and document ACL entries.

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| org_id | uuid | FK |
| collection_id | uuid | null; FK `(org_id, collection_id)` |
| document_id | uuid | null; FK `(org_id, document_id)` |
| principal_type | `principal_type` | user, group, department, role |
| principal_id | uuid | null for `role` |
| principal_role | `org_role` | non-null only for `role` |
| permission | `permission` | read, contribute, manage |
| effect | `grant_effect` | allow, deny |
| created_by | uuid | FK users |
| created_at | timestamptz | |
| revoked_at, revoked_by | | null while active |

Checks: exactly one of `collection_id`, `document_id`; principal fields consistent with `principal_type`.
Partial unique on active grants: `(resource, principal, permission, effect) WHERE revoked_at IS NULL`.
Indexes: `(org_id, document_id) WHERE revoked_at IS NULL`, `(org_id, collection_id) WHERE revoked_at IS NULL`, `(org_id, principal_type, principal_id)`.
Revoked rows are kept as **revocation history**.

**`access_elevations`**

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| org_id, user_id | uuid | FKs |
| collection_id / document_id | uuid | exactly one non-null |
| reason | text | 10–500 chars |
| granted_at | timestamptz | default now() |
| expires_at | timestamptz | `CHECK (expires_at > granted_at AND expires_at <= granted_at + interval '24 hours')` |
| revoked_at, revoked_by | | null |

Index: `(org_id, user_id) WHERE revoked_at IS NULL`.

### 3.3 Processing and indexes (Phase 4)

**`chunks`**

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK; deterministic `uuid5(version_id, chunk_config_version, ordinal)` |
| org_id, document_id, version_id | uuid | composite FKs, `ON DELETE CASCADE` from version |
| parent_chunk_id | uuid | null; FK self (section-level parent) |
| ordinal | integer | unique `(version_id, ordinal)` |
| kind | `chunk_kind` | section, passage, table, table_rows |
| text | text | the exact extracted text the citation offsets refer to |
| section_path | text[] | heading trail, e.g. `{"4 Leave","4.2 Parental leave"}` |
| page_start, page_end | integer | null for formats without pages |
| char_start, char_end | integer | offsets into the version's normalized extracted text |
| token_count | integer | analyzer tokens (BM25 document length) |
| content_hash | bytea | SHA-256 of `text` |

Indexes: `(org_id, version_id)`.

**`chunk_terms`** — BM25 postings (see [ADR-002](adr/002-exact-bm25-in-postgres.md)).

| Column | Type | Constraints |
|---|---|---|
| org_id | uuid | |
| chunk_id | uuid | FK chunks `ON DELETE CASCADE` |
| version_id | uuid | denormalized for filtering |
| term | text | analyzer output |
| tf | integer | > 0 |

PK `(chunk_id, term)`; index `(org_id, term, version_id) INCLUDE (chunk_id, tf)`.

**`pipeline_stage_runs`** — `id, org_id, version_id, job_id, stage, attempt, status, started_at, finished_at, duration_ms, error_code, metrics jsonb (counts only)`. Index `(org_id, version_id)`.

**`jobs`** — not tenant-filtered by RLS for the worker role (see ADR-007), but carries `org_id`.

| Column | Type | Constraints |
|---|---|---|
| id | uuid | PK |
| org_id | uuid | null for system jobs |
| kind | text | `ingest_version`, `purge_document`, `reindex_version`, `run_evaluation`, … |
| payload | jsonb | IDs and options only, never content |
| status | `job_status` | queued, running, succeeded, failed, dead |
| priority | smallint | default 100 |
| attempts, max_attempts | integer | default 0 / 5 |
| run_after | timestamptz | backoff schedule |
| lease_owner | text | worker instance ID |
| lease_expires_at | timestamptz | |
| idempotency_key | text | unique when not null |
| last_error | text | safe error code + short message, no content |
| created_at, updated_at, finished_at | timestamptz | |

Index: `(priority, run_after) WHERE status = 'queued'`; `(lease_expires_at) WHERE status = 'running'`.

**`retrieval_configs`** — `id, org_id, name, strategy, params jsonb, is_default` · partial unique `(org_id) WHERE is_default`.

**Implementation notes (Phase 4).**

- `partially_processed` (keyword-indexed, no vectors) is retrievable: `authorized_versions` admits `completed` and `partially_processed`, and the `acl_epoch` trigger fires when retrievability changes.
- The first chunk of each section is its *head* (`kind = section` when it begins with the heading); the section's other chunks have `parent_chunk_id` pointing at the head.
- `pipeline_stage_runs.status` is one of `running`, `succeeded`, `failed`, `skipped`; stages are `extract`, `chunk`, `embed`, `index`, `verify`, `activate`.
- Chunk IDs are `uuid5(version_id, "chunks_v1:" + ordinal)`; vector rows hold only identifiers and the vector, never text (ADR-008; `chunk_embeddings` below).

**Retrieval tables (Phase 5).** `retrieval_traces(id, org_id, user_id, strategy, query_hash, params, stats, results, acl_epoch, latency_ms, created_at)` stores identifiers and scores only: no passage text and no query text (a SHA-256 and the analyzed stems in `stats`). `evaluation_runs(id, org_id, user_id, dataset, k, params, results, created_at)` stores metrics. Both have forced row-level security. `nexus.authorized_versions_among(user, org, versions[])` applies the `authorized_versions` rule to a given set (a test asserts equality).

**`version_embeddings`** (migration 0009, [ADR-011](adr/011-embedding-models-and-index-identity.md)) — one row per (version, embedding model identity), written only after that version's vectors are stored in `chunk_embeddings` under the model's key and counted. Tenant RLS (forced).

| Column | Type | Notes |
|---|---|---|
| org_id, version_id | uuid | FK `(org_id, version_id)` → `document_versions` ON DELETE CASCADE; PK `(version_id, embedding_key)` |
| embedding_key | text | `provider:model@revision:dims:vN` |
| provider, model, model_revision | text | e.g. `local`, `BAAI/bge-small-en-v1.5`, pinned commit |
| dimensions, format_version | integer | > 0 |
| chunk_count | integer | vectors stored and verified |
| embedded_at | timestamptz | |

Reprocessing a version deletes its rows (and its vectors for every model); dense retrieval requires a row for the active model for every readable version. Migration 0010 deleted all rows, because the vectors they recorded were in Qdrant (runbooks: reindex after upgrading).

**`chunk_embeddings`** (migration 0010, [ADR-012](adr/012-pgvector-in-postgres.md)). One dense vector per (chunk, embedding model identity), stored with pgvector. The `vector` type lives in schema `extensions`, installed by `infrastructure/postgres/enable-pgvector.sql` before migrating. Tenant RLS (forced). There is no text column: chunk text stays in `chunks` and is loaded only after authorization (ADR-008).

| Column | Type | Notes |
|---|---|---|
| org_id, chunk_id | uuid | FK `(org_id, chunk_id)` → `chunks` ON DELETE CASCADE; PK `(chunk_id, embedding_key)` |
| document_id, version_id | uuid | FK `(org_id, version_id)` → `document_versions` ON DELETE CASCADE |
| embedding_key | text | the model identity, as in `version_embeddings`; searches filter on it, so one model never reads another's vectors |
| dimensions | integer | 1–4096; `CHECK (vector_dims(embedding) = dimensions)` |
| embedding | `extensions.vector` | finite values only (rejected in code before insert) |

Indexes: `(org_id, embedding_key, version_id)` for search, `(version_id)` and `(document_id)` for replacement and purge. Search is exact cosine distance (`<=>`) over the authorized versions. There is no approximate (HNSW) index: an approximate index applied before the authorization filter can return fewer results than asked for (ADR-012).

### 3.4 Conversations and answers (Phase 6)

**`conversations`** — `id, org_id, user_id, title, created_at, updated_at, deleted_at`. Only the creator can access (no sharing in v1). Index `(org_id, user_id, updated_at desc)`.

**`messages`**

| Column | Type | Notes |
|---|---|---|
| id, org_id, conversation_id | uuid | composite FK |
| role | `message_role` | user, assistant |
| content | text | user question, or rendered answer text |
| answer | jsonb | structured answer (statements, kinds, markers) — assistant only |
| answer_mode | `answer_mode` | generated, evidence_only, abstained |
| abstention_reason | `abstention_reason` | no_evidence, insufficient_evidence, conflicting_evidence, validation_failed, provider_unavailable |
| status | `message_status` | streaming, complete, failed, stopped |
| provider, model, prompt_version | text | |
| input_tokens, output_tokens | integer | |
| cost_usd | numeric(12,6) | estimated |
| latency_ms | integer | |
| retrieval_trace_id | uuid | FK |
| created_at | timestamptz | |

**`message_citations`** — `id, org_id, message_id, marker, chunk_id, version_id, document_id, quote_start, quote_end, support (direct, inference, conflict)`. Rows are written **only after** validation.

**`retrieval_traces`** — `id, org_id, user_id, message_id, query_hash, strategy, config jsonb, stages jsonb (chunk IDs, ranks, scores, drop reasons, timings — no text), authorized_set_size, created_at`.

**`feedback`** — `id, org_id, message_id, user_id, rating (up, down), category (incorrect, missing_citation, irrelevant, outdated, permission_problem, other), comment ≤ 2000, created_at` · unique `(message_id, user_id)`.

### 3.5 Audit, analytics, evaluation

**`audit_events`** (Phase 2) — `id bigint identity, org_id null, actor_user_id, action, target_type, target_id, decision (allow, deny, not_applicable), via_elevation bool, request_id, metadata jsonb, created_at`. The application role has `INSERT` and `SELECT` only (append-only). Metadata never contains document text, tokens, passwords or full queries (queries are stored as a hash plus length; admins may enable storing query text per org setting, default off).

**`auth_sessions`** (Phase 2, added during implementation) — `user_id`, `session_hash` (`sha256(iss|sub|session id or iat)`), `first_seen_at`. One row per login session; its first insert is what writes the `auth.login` audit event ("first request per session"). RLS: own rows only.

**`idempotency_keys`** (Phase 2, added during implementation) — `user_id`, `key`, `request_hash`, `status_code`, `response jsonb`, `created_at`; unique on `(user_id, key)`; replays within 24 h return the stored response, a different request under the same key returns 422. The response stored for invitations never contains the invitation token, so a replay returns `token: null`. RLS: own rows only.

Deviations from the Phase 0 design, made for Phase 2: `text` plus a lowercase CHECK instead of `citext` (no extension needed on Supabase or locally); the audit decision value is `not_applicable` instead of `n/a`; the two tables above. A deferred constraint trigger (`memberships_active_owner`) enforces "at least one active owner" in the database, in addition to the API check.

**`usage_events`** (Phase 5–6) — `id, org_id, user_id, request_id, kind (embedding, rerank, generation), provider, model, input_tokens, output_tokens, units, unit_price_version, cost_usd, latency_ms, created_at`.

**`eval_datasets`**, **`eval_cases`** (question, expected facts, expected chunk/document references, acting user/role, tenant, case type: answerable / unanswerable / conflict / injection / leakage), **`eval_runs`** (config snapshot, git SHA, model versions, started/finished, status), **`eval_results`** (per case: retrieved IDs, metrics, verdicts) — Phase 5, expanded in Phase 11.

Later phases add `bookmarks`, `knowledge_gaps` and `conflict_reports` (Phase 9).

---

## 4. Deletion behaviour summary

| Action | Database | Vectors (`chunk_embeddings`) | Storage |
|---|---|---|---|
| Archive | `lifecycle_status = archived` (instant exclusion) | kept | kept |
| Restore | `active` | kept | kept |
| Permanent delete | `deleting` immediately (tombstone) → chunks/postings deleted → `deleted`, row retained with title cleared to `[deleted]` for audit integrity | rows deleted by `document_id`, then count verified = 0 | all version objects deleted, then verified absent |
| Organization deleted | all rows removed by purge job after a 7-day grace period | removed with the organization's chunks (cascade) | prefix deleted |

### Bookmarks (Phase 9, migration 0008)

`bookmarks(id, org_id, user_id, document_id, note ≤ 500, created_at)`, unique per (user, document), composite FK to `documents`, tenant RLS. Listing joins to documents the user can still list, so losing access hides the bookmark without deleting it.

# ADR-012: Chunk vectors in PostgreSQL with pgvector; Qdrant removed

- Status: **Accepted** (owner decision on the deployment target)
- Supersedes: the Qdrant storage parts of [ADR-011](011-embedding-models-and-index-identity.md) (point 4) and [ADR-008](008-chunk-text-and-provenance-in-postgres.md) ("Qdrant holds ids only")
- Keeps: everything else in ADR-011 (approved models, identity keys, per-version records, staged re-embedding, degraded fallback) and ADR-003 (query-time authorized version set)

## Context

The owner set the deployment target:
- frontend on Vercel and API on Render, as before;
- one free Supabase PostgreSQL instance holding the keyword **and** the vector index, with no separate vector database;
- embeddings from a local open-source model in the container (BGE Small, ADR-011).

The owner chose the local model over Gemini's free tier, because Google may use free-tier inputs.

Until now, vectors lived in Qdrant (local container, Qdrant Cloud in production). That meant a second service to run, secure and keep in step with PostgreSQL.

## Decision

1. **Table `nexus.chunk_embeddings`** (migration 0010). Each row holds:
   - `(org_id, chunk_id, document_id, version_id, embedding_key, dimensions, embedding extensions.vector)`;
   - primary key `(chunk_id, embedding_key)`.

   There is no text column; chunk text stays in `nexus.chunks` (ADR-008).
2. **Identity on every row.**
   - `embedding_key` is the full ADR-011 identity: `provider:model@revision:dims:vN`.
   - A check constraint requires `vector_dims(embedding) = dimensions`.
   - Every query selects exactly one key, so two models' vectors are never compared, even at equal dimensions.
   - Rows of other models stay until an operator removes them; a model switch never deletes the previous index.
3. **Tenant isolation and lifecycle are the database's.**
   - Row-level security is forced with the same tenant policy as every other table.
   - Foreign keys to `nexus.chunks` and `nexus.document_versions` use `ON DELETE CASCADE`, so a chunk's vectors cannot outlive it.
   - The application still deletes explicitly per version and per document, and the purge job verifies a count of zero.
4. **Exact search.** For one query, distances are computed only over the vectors of versions the caller may read:
   - `ORDER BY embedding <=> query` within `org_id`, `embedding_key` and `version_id = ANY(authorized)`;
   - a B-tree index serves `(org_id, embedding_key, version_id)`.

   There is no approximate (HNSW/IVFFlat) index. A filtered approximate search can return fewer than *k* results when the permission filter removes most candidates, and an index build needs memory the free database does not have.
5. **Each search plans for its own values.** The search transaction runs `SET LOCAL plan_cache_mode = force_custom_plan`. Measured without it, PostgreSQL switched the prepared statement to a generic plan after a few runs on one connection, and the same search went from about 30 ms to 1.2–1.5 s. A test checks the setting precedes every search.
6. **Extension placement.**
   - pgvector must be installed in schema `extensions` (where Supabase installs extensions) by a privileged role: `infrastructure/postgres/enable-pgvector.sql`.
   - The migration role is not a superuser and pgvector is not a trusted extension, so Alembic only checks it is there. If it is missing or in another schema, migration 0010 stops with the exact command to run.
7. **Readiness.** The `vector_store` check now verifies the extension and the table in the same database. The API contract and the status page are unchanged.
8. **No data migration from Qdrant.**
   - Migration 0010 deletes the `version_embeddings` records, because the vectors they describe are not in PostgreSQL.
   - Dense and hybrid search then report `degraded: index_incomplete` and run keyword retrieval until an administrator runs the embedding reindex (`docs/runbooks.md`).

## Measurements

All measured locally (4-core development machine, pgvector 0.8.1 on PostgreSQL 17.8 in Docker). Command: `pytest tests/bench/test_measure_ingestion.py -k pgvector -m bench -s -o addopts=""`.

| Chunks | Dimensions | Table + indexes | Exact top-50 search, p50 / p95 |
|---|---|---|---|
| 5,000 | 384 | 11.0 MB (2.2 KB per chunk) | 8 / 9 ms |
| 20,000 | 384 | 43.3 MB (2.2 KB per chunk) | 34 / 47 ms |
| 20,000 | 768 | 85.6 MB (4.3 KB per chunk) | 124 / 172 ms |

- At 768 dimensions a vector exceeds PostgreSQL's inline size and is stored out of line, which explains the larger jump.
- The golden set v2 with real BGE gives **identical** metrics to the Qdrant implementation: all 135 values match. The corpus is small, so both returned the exact nearest neighbours.

API container under Render Free's limits, emulated with Docker (`--memory 512m --cpus 0.1`, database local, so no network latency):

| | Default ONNX threads | `NEXUS_EMBEDDING_THREADS=1` |
|---|---|---|
| Startup to ready | 45 s | 39 s |
| Memory idle / peak | 349 / 369 MiB | 351 / 359 MiB |
| Ingest the 10 demo documents | 92 s | 31 s |
| Hybrid search p50 / p95 (sequential) | 2.8 / 3.9 s | 0.38 / 1.1 s |
| 8 concurrent hybrid searches, p50 | 18 s | 3.5 s |

One thread is set in `render.yaml`: with one thread per host core, the CPU quota throttles inference.

## Consequences

- **Fewer services and fewer secrets.** No Qdrant URL or key, and no second store to keep in step. Removing `qdrant-client` shrinks the image's application layer from 470 to 443 MB.
- **Permissions and vectors share one transaction model and one RLS policy.** A purge or reprocess cannot leave vectors that the database does not know about.
- **Free-tier capacity.** BGE vectors cost about 2.2 KB per chunk. Chunk text and BM25 postings come on top. Supabase Free's 500 MB database therefore bounds the corpus to roughly tens of thousands of chunks, not hundreds of thousands. Measure on the real corpus.
- **Exact search cost grows linearly** with the number of chunks a caller may read. At about 100k readable chunks per organization, add an HNSW index with pgvector's iterative scans, and verify that filtered recall stays complete before relying on it.
- **Not verified:**
  - on Supabase itself: its pgvector version and the latency of its shared CPU;
  - on Render itself: the emulation above is not Render;
  - network latency between Render and Supabase.

  These are checked during deployment (`docs/deployment.md`).

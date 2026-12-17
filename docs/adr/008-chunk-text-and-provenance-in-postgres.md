# ADR-008: Chunk text and provenance stored in PostgreSQL; Qdrant holds no text

- Status: **Accepted** (Phase 0). Storage location amended by [ADR-012](012-pgvector-in-postgres.md): vectors now live in `nexus.chunk_embeddings` (pgvector), which, like Qdrant before it, holds ids and the vector only, never text.
- Phase: 4

## Context

Citations need exact text, offsets, pages and sections. Retrieval must never load unauthorized text into the reranker or the model.

## Decision

- `chunks.text` in PostgreSQL is the canonical passage text; citation offsets refer to it.
- Qdrant points contain the vector and the immutable payload `{org_id, document_id, version_id}` only. Search returns chunk IDs and scores.
- Text is loaded from PostgreSQL **after** candidates are revalidated against `V`.
- Provenance per chunk: document, version, page range, section path, character offsets into the version's normalized text, content hash, chunking config snapshot.

## Consequences

- A compromised or misconfigured Qdrant cannot leak document text.
- Qdrant is fully rebuildable from PostgreSQL + storage.
- PostgreSQL storage grows with corpus size; measured against the Supabase Free limit.

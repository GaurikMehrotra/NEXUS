# ADR-003: PostgreSQL-authoritative access with a query-time authorized version set

- Status: **Accepted** (Phase 0). Revises the assessment's proposal of copying principals into Qdrant payloads. Since [ADR-012](012-pgvector-in-postgres.md) the dense filter is the same `org_id = X AND version_id ∈ V` condition in SQL over `nexus.chunk_embeddings` (pgvector); Qdrant is no longer used.
- Phase: 3 (access), 5 (retrieval)

## Context

The assessment proposed storing `allowed principals` in each Qdrant point's payload and pre-filtering on them, then revalidating in PostgreSQL. That requires synchronizing every grant, group and membership change into Qdrant payloads, creates windows where payloads are stale, and duplicates authorization logic in two places.

## Decision

For each request, the `access` module computes the **authorized version set** `V` in PostgreSQL (definition in [authorization.md §5](../security/authorization.md#5-the-authorized-version-set)). Retrieval uses `V` as:

- the Qdrant filter: `org_id = X AND version_id ∈ V` (payload holds only `org_id`, `document_id`, `version_id`, all immutable for a point);
- the BM25 corpus;
- the revalidation set after fusion and before citations.

Qdrant payloads contain **no permission data**.

## Consequences

- Revocation, deletion, archiving and version switches are effective on the next request with no index writes. There is nothing to get out of sync.
- One implementation of the access rules, in SQL, tested directly.
- `V` grows with the number of readable documents (one ID per document, not per chunk). Qdrant handles `match any` over thousands of values comfortably; organizations with very large readable sets (≈ > 50k documents) would need a different approach. Planned migration path, if ever needed: add immutable-ish principal payloads as a **pre-filter only**, keep `V`-revalidation as the authority.
- Phase 5 measures the cost of computing `V` and of the Qdrant filter at 1k and 10k documents and records the numbers.

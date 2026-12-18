# Architecture Decision Records

Short records of decisions that are expensive to reverse. Format: context, decision, consequences. A superseded ADR is kept and marked, never deleted.

| ADR | Title | Status |
|---|---|---|
| [001](001-pdf-extraction-libraries.md) | PDF extraction with pypdfium2 and pdfplumber (no PyMuPDF) | Accepted |
| [002](002-exact-bm25-in-postgres.md) | Exact Okapi BM25 in PostgreSQL over the authorized corpus | Accepted |
| [003](003-query-time-authorized-version-set.md) | PostgreSQL-authoritative access with a query-time authorized version set | Accepted |
| [004](004-admin-content-separation-and-elevation.md) | Administrators do not read content by default; audited elevation | Accepted |
| [005](005-postgres-job-queue.md) | Durable PostgreSQL job queue with replaceable interface | Accepted |
| [006](006-authentication-verification.md) | JWT verification via JWKS; guarded local dev signer | Accepted |
| [007](007-rls-and-database-roles.md) | Private schema, database roles and Row Level Security | Accepted |
| [008](008-chunk-text-and-provenance-in-postgres.md) | Chunk text and provenance stored in PostgreSQL; Qdrant holds no text | Accepted (vector store amended by 012) |
| [009](009-answer-modes-and-citation-validation.md) | Answer modes (generated / evidence-only / abstained) and server-side citation validation | Accepted |
| [010](010-provider-adapters.md) | Provider adapters; S3 API for all object storage | Accepted |
| [011](011-embedding-models-and-index-identity.md) | Approved embedding models, model-specific indexes and staged re-embedding | Accepted (storage amended by 012) |
| [012](012-pgvector-in-postgres.md) | Chunk vectors in PostgreSQL with pgvector; Qdrant removed | Accepted |

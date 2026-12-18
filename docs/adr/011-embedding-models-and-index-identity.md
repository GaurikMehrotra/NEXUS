# ADR-011: Approved embedding models, model-specific indexes and staged re-embedding

- Status: **Accepted** (owner decision on the embedding comparison; implemented in the embedding PR)
- Builds on: [ADR-008](008-chunk-text-and-provenance-in-postgres.md) (Qdrant holds no text), [ADR-010](010-provider-adapters.md) (provider adapters)
- Amended by: [ADR-012](012-pgvector-in-postgres.md). Point 4 (one Qdrant collection per identity) is replaced by one PostgreSQL table whose rows each carry the identity key; everything else here stands.

## Context

Dense retrieval needs an embedding model. The owner approved exactly two:

| Provider | Model | Dimensions | Licence | Where text goes |
|---|---|---|---|---|
| `local` (default) | `BAAI/bge-small-en-v1.5`, ONNX (quantized export `Qdrant/bge-small-en-v1.5-onnx-Q`) via FastEmbed, CPU | 384 | MIT | nowhere: inference runs in the NEXUS process |
| `gemini` (optional) | `gemini-embedding-001` | 768 (`outputDimensionality`) | Google API terms | Google's API: **paid tier only** |

No reranker is approved. The `hybrid_rerank` strategy stays unavailable (409) and nothing reranker-related is installed.

Vectors from different models are never comparable, even when their dimensions are equal. A model switch must therefore never serve, or silently reuse, another model's vectors. It also must not destroy the index currently in use.

## Decision

1. **Exactly one model per provider, no silent substitution.** `NEXUS_EMBEDDING_PROVIDER` is `local` (the default), `gemini` or `none` (keyword only). Settings validation rejects any other model or dimension for a provider. `gemini` additionally requires `NEXUS_GEMINI_EMBEDDING_API_KEY` and an explicit `NEXUS_GEMINI_EMBEDDING_PAID_TIER=true`, so confidential text is never sent to the unpaid tier. A missing Gemini key does not affect the local provider.
2. **A pinned, verified model.** `app/ingestion/model_files.py` pins the Hugging Face repository to a 40-character commit, plus the SHA-256 and size of each of its five files (67.2 MB in total):
   - Loading uses `local_files_only=True` and verifies every checksum first. Missing or modified files stop startup with an actionable message.
   - Downloads happen only through `python -m app.ingestion.model_files prepare`: at image build time (Dockerfile), in CI (cached) or once by an operator. They never happen at API start or during a request.
3. **Model identity everywhere.** `EmbeddingIdentity(provider, model, revision, dimensions, format_version)` has a stable key, e.g. `local:BAAI/bge-small-en-v1.5@aa8f8b0…:384:v1`. Bumping `format_version` (a change in how documents are prepared for a model) gives a new identity.
4. **One Qdrant collection per identity.** The collection name is `{NEXUS_QDRANT_COLLECTION}_{suffix}`, e.g. `nexus_chunks_bge_small_384` or `nexus_chunks_gemini_768`.
   - Each collection stores the identity in its Qdrant metadata, alongside its size and distance.
   - At startup, and before every write, the collection is validated. A size, distance or identity mismatch fails fast (`VectorIdentityError`).
   - A collection without identity metadata is never reused.
5. **Per-version embedding records.** `nexus.version_embeddings (version_id, embedding_key, provider, model, model_revision, dimensions, format_version, chunk_count, embedded_at)` is tenant-RLS-protected.
   - A row is written only after the version's vectors are stored in that model's collection and counted.
   - Reprocessing a version deletes its rows and its vectors in *every* model's collection, before new chunks are served.
   - Deleting a document removes its vectors from every model's collection.
6. **Dense retrieval only over a complete index.** A `dense` or `hybrid` search first checks that every version the caller may read has a row for the active model. If not (`index_incomplete`), or if query embedding fails (`embedding_unavailable`):
   - the search runs keyword retrieval instead;
   - the response reports `strategy: "bm25"`, `requested_strategy`, and a `degraded` object with the reason;
   - the UI shows a notice.

   Another model's vectors are never used in its place. Evaluation runs mark such a strategy `degraded` rather than report keyword scores as dense ones.
7. **Answers need keyword evidence.** Dense retrieval always returns nearest neighbours, even for nonsense, and fused scores have no absolute meaning. Answering therefore requires at least one passage with a BM25 score of at least `NEXUS_ANSWER_MIN_BM25_SCORE` in every strategy. Otherwise it abstains exactly as without embeddings (`no_evidence` / `insufficient_evidence`). Dense retrieval improves ranking; it never turns "nothing matched" into an answer.
8. **Staged migration with `embed_version` jobs.**
   - `POST /orgs/{org}/embeddings/reindex` (admin, audited) queues one job per searchable version that has no record for the configured model:
     - in bounded batches (`limit`, ≤ 5000);
     - skipping versions that already have a pending job;
     - serialized per organization.
   - Each job:
     - re-embeds the stored chunk text (no re-extraction);
     - writes only to the configured model's collection, using deterministic point IDs (re-runs overwrite, never duplicate);
     - verifies the count;
     - records the version under the ingestion advisory lock.

     If the chunks changed meanwhile (fingerprint of ordinal and content hash), the job withdraws its record and retries.
   - Jobs retry with backoff. A job queued for another model fails permanently (`embedding_model_changed`).
   - `GET /orgs/{org}/embeddings/status` reports progress: searchable, embedded, pending and failed counts, `ready`, and the other models' indexes.
   - Old collections are never deleted automatically. An operator removes them after validating the new index (runbook).
9. **Bounded resources.** Local inference runs in a worker thread behind a capacity limiter of 1, with ONNX batch size `NEXUS_EMBEDDING_BATCH_SIZE` (default 1: measured fastest and smallest, see free-tier-constraints). Gemini batches up to 100 texts per request. Gemini also has:
   - a client-side request-rate limit;
   - bounded exponential backoff with jitter, honouring `Retry-After` up to 60 s;
   - a timeout;
   - the key in a header;
   - usage counters.

   Neither provider logs document text, queries or keys.
10. **Query formatting.**
    - BGE: queries get BAAI's documented instruction ("Represent this sentence for searching relevant passages: "); documents get none.
    - Gemini: `RETRIEVAL_QUERY` and `RETRIEVAL_DOCUMENT` task types.

## Consequences

- Switching provider or model means a full re-embed into a new collection. Until it completes, searches degrade to keyword retrieval and say so. The previous collection stays intact, so rolling back is a configuration change.
- The image carries the model (+65 MB) and its runtime (onnxruntime and tokenizers, about +200 MB of site-packages).
- With 400-word chunks, dense or numeric text can exceed BGE's 512-token input. The tail of such a chunk is not represented in its vector, though BM25 still indexes all of it. Ingestion records `truncated_inputs` per version.
- The Gemini adapter is verified against a mocked transport only. A live call requires a paid-tier key, and none has been made.

# ADR-010: Provider adapters; S3 API for all object storage

- Status: **Accepted** (Phase 0)
- Phase: 1 (storage), 4 (embedder), 5 (reranker), 6 (generator), 1+ (tracer)

## Decision

Interfaces in `app/providers`, selected by configuration, each with a fake used in tests:

| Interface | Implementations |
|---|---|
| `ObjectStorage` | `S3Storage` (Supabase Storage S3 endpoint, Cloudflare R2, AWS S3, local S3-compatible server); `InMemoryStorage` (tests only) |
| `Embedder` | `FastEmbedEmbedder` (local ONNX); hosted embedding API adapter if Render CPU proves too slow (decided with measurements in Phase 4) |
| `Reranker` | `NoReranker`, `LocalCrossEncoderReranker` (dev), `CohereReranker` (optional) |
| `Generator` | `GeminiGenerator` (optional), `LocalGenerator` (OpenAI-compatible local endpoint, e.g. a local model server), none → evidence-only |
| `Tracer` | `NoopTracer`, `LangfuseTracer` |

Every model artifact (embedding model, reranker model) is chosen with a recorded publisher, license, size, runtime needs and purpose before download, per the owner's requirement, and listed in the licensing document.

## Consequences

- One storage code path for every backend (S3 API), so local tests exercise the same code as production.
- Paid or trial providers are never required: each interface has a free local or "none" option.

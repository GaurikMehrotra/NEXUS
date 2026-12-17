# Free-Tier Deployment Constraints

Status: **Phase 0 — planning document.** Figures below are what we understand of each provider's free offering at the time of writing. **They change often and are not guaranteed.** Every figure is re-checked against the provider's current pricing page in Phase 12, and this document will then carry the verification date per row. NEXUS does not promise permanent free hosting.

Target: **$0 per month** for the public portfolio deployment, no paid API required for the basic demo path, no credit card where avoidable.

| Provider / role | Limit or behaviour (to verify) | Impact on NEXUS | Mitigation / design response |
|---|---|---|---|
| **Render Free** — backend | ~512 MB RAM, fractional CPU; service sleeps after ~15 min idle and takes up to about a minute to wake; monthly free instance-hour allowance; ephemeral filesystem; no free background workers or cron | Cold starts; slow local embedding on a fractional CPU; no persistent local files; no separate worker | In-process worker on the Postgres queue with leases (ADR-005); small embedding model; file and page limits; nothing stored on local disk; frontend shows "backend waking up" state; GitHub Actions scheduled ping as best-effort; embedding adapter can switch to a hosted embedding API if measured CPU cost is too high |
| **Vercel Hobby** — frontend | Non-commercial use only; function duration and bandwidth limits | Fine for portfolio; not for a commercial launch | Frontend is mostly static/client-rendered; long work happens in the backend |
| **Supabase Free** — Postgres (with pgvector), Auth, Storage | ~500 MB database, which also holds the vectors (about 2.2 KB per 384-d chunk, ADR-012); ~1 GB file storage; per-file upload limit (~50 MB); limited egress; projects **pause after about a week of inactivity**; limited number of free projects; built-in auth email sending is heavily rate-limited | Chunk text + BM25 postings + traces consume DB space; real sign-up email verification may hit email limits; paused project breaks the demo | Measure storage per 100 pages in Phase 4 and set corpus caps; trace retention policy; configure a free custom SMTP provider or pre-provisioned demo accounts for the public demo; documented "re-activate and re-seed" runbook |
| ~~Qdrant Cloud Free~~ — vectors | **No longer used** (2026-12-17, [ADR-012](adr/012-pgvector-in-postgres.md)): vectors are stored in the Supabase database with pgvector | One fewer service that can be suspended | — |
| **Gemini API free tier** — generation | Per-minute and per-day request limits per model; free-tier data may be used to improve Google products; not available in all regions | Quota exhaustion; confidentiality | Per-org daily generation budget; automatic evidence-only fallback when quota or key is unavailable; demo data fictional; warning in admin UI |
| **Cohere trial** — reranking | Low monthly call cap; trial keys restricted to non-production use | Cannot be relied on in a public demo | Default reranker on the free deployment is **none**; Cohere is optional and labelled; local reranker for development and evaluation |
| **Langfuse Hobby** — tracing | Monthly event/unit cap; short data retention; few seats | Traces may be dropped when the cap is hit | Optional; NEXUS keeps its own traces and usage in Postgres, so dashboards never depend on Langfuse |
| **GitHub Actions** | Free for public repositories on standard runners; private repositories have a monthly minute allowance; scheduled workflows may be delayed and are disabled after 60 days without repository activity | Scheduled wake-ups are unreliable | Documented as best-effort; nothing correctness-critical depends on them |
| **Hugging Face** (model download) | Free downloads; rate limits for anonymous access | Model fetch at build time | The approved model is downloaded at image build time (or into a CI cache) from a pinned revision and checksum-verified; never at start or request time. Plain HTTPS (`HF_HUB_DISABLE_XET=1`) |

## Corpus budget for the public demo (initial targets, verified in Phase 4/12)

| Item | Target |
|---|---|
| Documents | ≤ 50 |
| Total pages | ≤ 1,000 |
| Max file size | 10 MB (configurable; below the storage provider's limit) |
| Max pages per PDF | 300 |
| Chunks | ≤ 10,000 |
| Retrieval trace retention | 30 days |

## Local alternative

Everything runs locally with Docker (`postgres` with pgvector, a local S3-compatible server) plus the backend and frontend, with fake or local providers. No account or API key is needed to run the full product and its test suite locally.

## Measured ingestion costs (Phase 4)

Measured with `pytest tests/bench -m bench -s` on the development container (shared CPU) against local PostgreSQL 17, Qdrant and versitygw, keyword-only indexing. Corpus: synthetic English-like text, ~450 words per page, 100 pages per document (CSV: 12 dense rows per page). Order-of-magnitude figures, not production content.

| Format | File KB | Chunks | Postings | Seconds / 100 pages (whole job) | Stage ms: extract / chunk / index | DB MB / 100 pages |
|---|---|---|---|---|---|---|
| PDF | 464 | 365 | 5 343 | 2.40 | 397 / 1 475 / 430 | 2.06 |
| DOCX | 74 | 301 | 5 960 | 2.88 | 494 / 1 856 / 465 | 2.06 |
| HTML | 320 | 301 | 5 836 | 2.21 | 25 / 1 649 / 477 | 1.97 |
| Markdown | 318 | 301 | 5 939 | 2.55 | 37 / 1 711 / 729 | 2.02 |
| CSV | 348 | 300 | 7 915 | 2.31 | 24 / 1 738 / 492 | 2.65 |

- **Time per page:** about 0.022–0.029 s per page for the whole job without embeddings; chunking (sentence splitting and token analysis) dominates and is the first optimization target. Embedding time is not included and will dominate once a model is enabled.
- **Database:** about 2 MB per 100 pages (chunks, text, postings and their indexes), i.e. roughly 20 KB per page; the 500 MB free-tier database holds on the order of 25 000 pages before documents, audit and answers.
- **Qdrant memory per 1 000 chunks** (historical; Qdrant was replaced by pgvector, see below) (RSS delta after 20 000 random points, cosine, keyword payload indexes, vectors in RAM): 384 dims 2.9 MiB, 768 dims 7.2 MiB, 1 024 dims 4.3 MiB. The measurement is noisy (allocator and memory mapping); the arithmetic floor is 1.5 MiB (384), 3 MiB (768) and 4 MiB (1 024) per 1 000 vectors in float32. Re-measure with the approved model's dimensions.

## Measured retrieval costs (Phase 5)

`pytest tests/bench -m bench -s -k retrieval` on the development container (shared CPU), synthetic Zipf-distributed postings (25 terms per chunk, queries of three terms with high document frequency), one non-owner member querying an `internal` corpus, `bm25` only (dense strategies need a model). Latency includes resolving the authorized set; 30 queries per size.

| Documents | Chunks | BM25 p50 / p95 | Authorized-set p50 / p95 |
|---|---|---|---|
| 100 | 1 000 | 20 / 58 ms | 15 / 24 ms |
| 1 000 | 1 000 | 147 / 210 ms | 141 / 210 ms |
| 1 000 | 10 000 | 234 / 313 ms | 147 / 212 ms |
| 10 000 | 10 000 | 1 642 / 2 180 ms | 1 609 / 2 196 ms |

- **The authorized set dominates**: `can_read` costs about 0.15 ms per document, so BM25 over 10 000 documents spends 98 % of its time deciding who may read what; scoring itself is about 90 ms for 10 000 chunks. This is the next optimization target (a set-based formulation of `can_read`). Caching the set by `acl_epoch` is **not** safe as is: elevations expire with time without bumping the epoch.
- Two fixes found by measurement: the scoring parameters must be cast to `float8` (an integer-typed bind parameter silently changed scores), and the query needs a custom plan (`plan_cache_mode = force_custom_plan`; a cached generic plan was 2.5× slower). Revalidating the few retrieved candidates uses `authorized_versions_among`, which costs O(candidates), not O(documents).



## Measured embedding costs (BGE Small, ADR-011)

Measured 2026-12-13 on the development container: Intel Xeon @ 2.30 GHz, **4 cores**, shared, no GPU. Model: `BAAI/bge-small-en-v1.5` (quantized ONNX export, revision `aa8f8b0…`) through FastEmbed 0.9.1 / onnxruntime 1.32. Reproduce with `cd backend && uv run python -m tests.bench.measure_bge --cache-dir DIR [--threads N] [--batch-size N]`; each mode runs in a fresh interpreter.

| Quantity | Measured |
|---|---|
| Download / model files on disk | 67,179,163 bytes (five pinned files; `model_optimized.onnx` 66.5 MB) |
| Image size | `/app` grows from 202 MB to 470 MB: +65 MB model, about +200 MB of site-packages (onnxruntime 78 MB, tokenizers, huggingface_hub, hf-xet …) |
| Process RSS, Python + API imports | 210 MB (174 MB without fastembed installed: `qdrant_client`, since removed, imported it when present) |
| Model initialisation | 0.18–0.33 s; RSS after load **420 MB** (+210 MB) |
| Single query embedding (warm) | p50 **4.5 ms** / p95 7.8 ms with 4 threads; p50 14.3 ms / p95 15.6 ms with 1 thread; first query 15–35 ms |
| Document throughput, golden chunks (25–41 tokens) | 144 chunks/s (4 threads), 59 chunks/s (1 thread), CPU utilisation ≈ threads |
| Document throughput, 400-word dense chunks (truncated at 512 tokens) | 16–18 chunks/s (4 threads), 5 chunks/s (1 thread) at batch size 1 |
| Peak RSS by ONNX batch size (400-word chunks, 1 thread) | batch 1: **454 MB**; 4: 551; 8: 679; 16: 935; 32: **1,070 MB**. Batch 1 was also the fastest (no padding to the longest text), so it is the default (`NEXUS_EMBEDDING_BATCH_SIZE=1`) |
| Concurrency | inference is serialized (one batch at a time per process); 32 concurrent queries: 0.16 s (4 threads) / 0.39 s (1 thread); RSS after mixed document + query load 424 MB |
| Full API container (`docker run`, in-process worker, model loaded) | idle **371 MiB**; ingesting 31 small documents: peak 378 MiB; 400 hybrid searches at 8 concurrent: peak **384 MiB**, search latency p50 179 ms / p95 242 ms (sequential: p50 31 ms / p95 48 ms) |
| Qdrant disk per 384-d point (historical, with payload indexes, before optimisation, WAL included) | ≈ 4.0 KB (raw vector 1.5 KB); 10,000 points ≈ 39 MB |

**Token lengths.** BGE truncates at 512 tokens (`[CLS]`/`[SEP]` included). NEXUS chunks target 220 and cap at 400 *analyzer* words:
- Golden-corpus chunks are short: median 25 tokens, max 41, none over 512.
- The corpus's own prose cut into 400-word windows: 490 tokens.
- Dense numeric policy text at 400 words: **~820 tokens**, so roughly the second third of such a chunk is not represented in its vector (BM25 still indexes all of it).

Ingestion records `truncated_inputs` per version. Chunk size was not changed in this work.

**Render Free (historical, 2026-12-13).** At the time, these figures did not establish compatibility: the container sat at 371–455 MiB against a 512 MB limit, on a faster CPU, and `render.yaml` kept `NEXUS_EMBEDDING_PROVIDER=none`. They are superseded by the emulated measurements below.

## Measured vector storage and Render Free emulation (pgvector, ADR-012)

Measured 2026-12-17 on the same 4-core development container, pgvector 0.8.1 on PostgreSQL 17.8 in Docker. Command: `pytest tests/bench/test_measure_ingestion.py -k pgvector -m bench -s -o addopts=""`. Search is exact (no approximate index), top 50, over every vector in the organization.

| Chunks | Dimensions | Table + indexes | Search p50 / p95 |
|---|---|---|---|
| 5,000 | 384 | 11.0 MB (2.2 KB per chunk) | 8 / 9 ms |
| 20,000 | 384 | 43.3 MB (2.2 KB per chunk) | 34 / 47 ms |
| 20,000 | 768 | 85.6 MB (4.3 KB per chunk) | 124 / 172 ms |

The API container (image without `qdrant-client`, BGE loaded, in-process worker) ran under Render Free's limits, emulated with `docker run --memory 512m --cpus 0.1`. The database was local, so there was no network latency:

| | Default ONNX threads | `NEXUS_EMBEDDING_THREADS=1` |
|---|---|---|
| Startup to ready | 45 s | 39 s |
| Memory idle / peak | 349 / 369 MiB | 351 / 359 MiB; no OOM |
| Ingest the 10 demo documents | 92 s | 31 s |
| Hybrid search p50 / p95, sequential | 2.8 / 3.9 s | 0.38 / 1.1 s |
| 8 concurrent hybrid searches, p50 / p95 | 18.1 / 20.8 s | 3.5 / 5.5 s |

At 0.1 CPU with one thread, BM25-only search took a p50 of 105 ms, dense 302 ms and hybrid 396 ms.

`render.yaml` now sets `NEXUS_EMBEDDING_PROVIDER=local` and `NEXUS_EMBEDDING_THREADS=1`, based on these figures. This is an **emulation**, not a measurement on Render. Render's CPU, its memory accounting and the network to Supabase are not measured. The deployment guide says what to check after the first deploy, and how to fall back to `none`.

## Verified figures (2026-12-09)

Checked against the providers' own documentation by web search on this date; re-check before relying on them.

| Provider | Verified | Source |
|---|---|---|
| Render Free web service | spins down after 15 minutes without inbound traffic; wake-up up to about a minute; 750 free instance hours per month; 512 MB RAM, 0.1 CPU; ephemeral filesystem | https://render.com/docs/free |
| Supabase Free | 500 MB database per active project; 1 GB file storage; projects with low activity over 7 days are paused; 2 active projects | https://supabase.com/docs/guides/platform/free-project-pausing, https://supabase.com/pricing |
| Qdrant Cloud Free (no longer used, ADR-012) | 1 node, 1 GB RAM, 0.5 vCPU, 4 GB disk; suspended after 1 week of inactivity, deleted after about 4 weeks if not reactivated (pages differ on how the 4 weeks are counted) | https://qdrant.tech/documentation/cloud/create-cluster/ |
| Supabase pgvector | **not re-verified**: the extension version available on the project and the speed of its shared CPU must be checked when deploying (deployment guide step 1.3) |  |
| Vercel Hobby | non-commercial personal use only; 100 GB fast data transfer; function duration limits differ between doc versions (check the current page) | https://vercel.com/docs/plans/hobby |
| Gemini API free tier, Cohere trial | **not re-verified** in this pass |  |

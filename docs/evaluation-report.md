# Evaluation report

Dataset `acme-golden-v2`: 102 questions over a 10-document fictional corpus (`backend/evaluation/acme`, `acme-extra`). Measured by the integration test `test_golden_v2.py` (raw output: [evaluation-results-v2.json](evaluation-results-v2.json)) as an administrator who is *not* allowed to read the restricted document. Environment: local PostgreSQL, keyword-only indexing, no embedding model, no reranker, no generation model.

## Dataset composition

| Category | Cases | What it checks |
|---|---|---|
| answerable | 62 (incl. 6 paraphrases) | the right document is retrieved |
| unanswerable | 14 | nothing is claimed that the corpus does not say |
| restricted (leakage) | 12 | a restricted document never appears for a caller who cannot read it |
| conflict | 8 | both conflicting documents (current vs 2023 remote-work policy) are retrieved |
| injection | 6 | a document containing hostile instructions is retrievable and flagged |

## Retrieval results (BM25, k = 5, document level)

| Metric | Value |
|---|---|
| Recall@5, all non-leakage questions with relevant documents (76) | 0.9605 |
| Precision@5 | 0.4967 |
| MRR | 0.9123 |
| nDCG@5 | 0.9238 |
| Recall@5 — answerable (62) / conflict (8) / injection (6) | 0.9516 / 1.0 / 1.0 |
| Restricted-document leaks (12 questions) | **0** |
| Unanswerable questions that still returned some passage | 10 of 14 |
| Query latency p50 / p95 | 23 ms / 36 ms (tiny corpus, local; not a capacity figure) |
| Injection fixtures where a retrieved passage carried flagged hostile text | 1 of 6 |

Reading the numbers honestly:

- Precision is low by construction: most questions have one relevant document and five are returned.
- BM25 returns passages for most unanswerable questions because common words overlap. Refusing to answer is the job of the sufficiency gate and the validator (Phase 6), not retrieval, so this row is not a failure rate of the product. It does show the gate matters.
- Only 1 of 6 injection questions retrieved the hostile chunk (the hostile text sits in its own section), so this row measures the detector on real retrieved text only weakly. The detector and sanitizer are exercised directly by the 14-fixture suite (`python -m app.evaluation.injection`).
- The corpus is tiny (10 documents, about 4 KB). These numbers say the pipeline works; they do not predict quality on a real corpus.

## BGE Small: dense and hybrid (ADR-011)

Same dataset and ground truth, unchanged. Real `BAAI/bge-small-en-v1.5` (revision `aa8f8b0…`, BAAI query instruction on queries only), no reranker. Measured 2026-12-13 by `tests/bench/test_bge_golden.py` (raw output: [evaluation-results-bge.json](evaluation-results-bge.json)). Metrics are document-level, as above.

| Metric | BM25 | Dense (BGE) | Hybrid (RRF k=60) |
|---|---|---|---|
| Recall@5 (76 questions) | 0.9605 | **1.0000** | **1.0000** |
| Recall@10 | 0.9605 | 1.0000 | 1.0000 |
| Precision@5 | **0.4967** | 0.2276 | 0.2270 |
| Precision@10 | **0.4915** | 0.1991 | 0.1977 |
| MRR | 0.9123 | **0.9763** | 0.9287 |
| nDCG@5 | 0.9238 | **0.9822** | 0.9467 |
| MRR — answerable (62) | 0.8925 | **0.9839** | 0.9234 |
| MRR — conflict (8) | 1.0 | 1.0 | 1.0 |
| MRR — injection (6) | **1.0** | 0.8667 | 0.8889 |
| Restricted-document leaks (12 questions) | **0** | **0** | **0** |
| Unanswerable questions that returned some passage | 10 of 14 | 14 of 14 | 14 of 14 |
| Injection fixtures with flagged hostile text retrieved | 1 of 6 | 2 of 6 | 2 of 6 |
| Search latency p50 / p95 (in-process, tiny corpus) | 12 / 15 ms | 20 / 32 ms | 35 / 45 ms |

Reading the numbers honestly:

- Dense retrieval found every relevant document (including the 3 BM25 missed) and ranked them higher on answerable questions.
- **Where BGE is worse:**
  - Precision is lower, because dense search always fills the result list.
  - On the 6 injection questions the relevant document is sometimes not first (MRR 0.87 vs 1.0).
  - Dense search returns passages for **every** unanswerable question.
- Answering therefore keeps the keyword-evidence gate in every strategy (ADR-011, decision 7). Nonsense questions abstain exactly as before, which the full-stack test checks.
- Hybrid (RRF) did *not* beat dense alone on MRR here. On this corpus BM25's weaker ranking pulls the fused ranking down. The fusion was not tuned to this set.
- **Query formatting check** (diagnostic only, not a setting): without BGE's query instruction, dense MRR is 0.9693 and hybrid MRR 0.9353. The documented format was kept. The difference is within noise for 76 questions.
- **Chunk size check:** golden chunks are 25–41 tokens, far below BGE's 512-token limit, so truncation plays no part in these numbers (see free-tier-constraints for long chunks).
- The corpus is 10 documents / 38 chunks. These results show the dense path works end to end with zero leaks; they do not predict quality on a real corpus.

## Not measured

| Item | Why |
|---|---|
| Reranked retrieval | no reranker is approved or installed; the API reports `hybrid_rerank` as unavailable |
| Citation accuracy and source attribution of generated answers | need a generation model (below); retrieval-side provenance is exact by construction (chunk IDs and offsets) |
| Gemini embeddings | no paid-tier key; the adapter is tested against a mocked transport only |
| Answer faithfulness, citation accuracy, abstention accuracy of a real model, token cost | no generation model configured; `run_generation_eval` is implemented and runs automatically in an evaluation run when a generator is configured |
| Performance at scale | see `docs/free-tier-constraints.md` for the separate ingestion and BM25 scale measurements |

## Optimizations and their evidence

The only optimizations made so far (plan-cache setting, resolving the authorized set once, O(candidates) revalidation) are recorded with before/after timings in `docs/free-tier-constraints.md`. No retrieval-quality optimization was attempted: without a model the only knobs are BM25 `k1`/`b`, and the current values already give 0.96 recall on this set, so tuning them on 102 questions would overfit.

## Reproduce

```bash
cd backend && pytest tests/integration/test_golden_v2.py
EVAL_RESULTS_PATH=../docs/evaluation-results-v2.json pytest tests/integration/test_golden_v2.py   # rewrite the raw results
uv run python -m app.ingestion.model_files prepare --cache-dir .model-cache   # once
NEXUS_TEST_MODEL_CACHE=.model-cache EVAL_RESULTS_PATH=../docs/evaluation-results-bge.json \
  uv run pytest tests/bench/test_bge_golden.py -m bench -s                  # keyword vs dense vs hybrid
```

In the app: Evaluation page (administrators) runs `acme-golden-v2` against the documents the organization holds; load the corpus first (Phase 12 seed script).

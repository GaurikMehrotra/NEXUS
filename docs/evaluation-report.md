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

## Not measured

| Item | Why |
|---|---|
| Dense, hybrid and reranked retrieval | no embedding model or reranker is approved or installed; the API reports them as unavailable |
| Answer faithfulness, citation accuracy, abstention accuracy of a real model, token cost | no generation model configured; `run_generation_eval` is implemented and runs automatically in an evaluation run when a generator is configured |
| Performance at scale | see `docs/free-tier-constraints.md` for the separate ingestion and BM25 scale measurements |

## Optimizations and their evidence

The only optimizations made so far (plan-cache setting, resolving the authorized set once, O(candidates) revalidation) are recorded with before/after timings in `docs/free-tier-constraints.md`. No retrieval-quality optimization was attempted: without a model the only knobs are BM25 `k1`/`b`, and the current values already give 0.96 recall on this set, so tuning them on 102 questions would overfit.

## Reproduce

```bash
cd backend && pytest tests/integration/test_golden_v2.py
EVAL_RESULTS_PATH=../docs/evaluation-results-v2.json pytest tests/integration/test_golden_v2.py   # rewrite the raw results
```

In the app: Evaluation page (administrators) runs `acme-golden-v2` against the documents the organization holds; load the corpus first (Phase 12 seed script).

# ADR-002: Exact Okapi BM25 computed in PostgreSQL over the authorized corpus

- Status: **Accepted** (Phase 0). Supersedes item C4 of the [technical assessment](../00-technical-assessment.md), which proposed Qdrant sparse vectors.
- Phase: 4 (postings), 5 (scoring)

## Context

The specification requires genuine BM25 keyword retrieval, compared against dense and hybrid retrieval with measured results. Options considered:

| Option | BM25? | Problem |
|---|---|---|
| PostgreSQL `ts_rank` / `ts_rank_cd` | **No.** No IDF, no BM25 term-frequency saturation or length normalization | Would be mislabelled |
| Qdrant sparse vectors with the `idf` modifier | Approximately: Qdrant computes IDF over the **whole collection**, and BM25 length normalization must be baked into the stored weights using an index-time `avgdl` | Corpus statistics span **all tenants and all permissions**. Term frequency in other tenants' and confidential documents changes the scores a user sees, which is both a semantics problem and a small information side channel. `avgdl` drifts as the corpus changes |
| ParadeDB `pg_search` (Tantivy BM25 in Postgres) | Yes | AGPL-3.0, and not available on Supabase |
| OpenSearch / Elasticsearch | Yes | Another service; no free managed tier that fits; statistics per shard, same cross-permission issue unless indexes per tenant |
| **Our own postings in PostgreSQL, scored in SQL** | **Yes, exactly** | We own the analyzer and the query; performance must be measured |

## Decision

Implement Okapi BM25 ourselves, with postings in PostgreSQL (`chunk_terms`) and scoring in one SQL query. **All corpus statistics are computed over the requesting user's authorized version set `V`**, so the score a user sees depends only on documents they are allowed to read.

### Scoring semantics

The retrieval unit ("document" in BM25 terms) is a **chunk**.

For query `Q` with distinct analyzed terms `t₁…tₙ` and chunk `D`:

```text
score(D, Q) = Σ_{t ∈ Q}  IDF(t) · ( tf(t,D) · (k1 + 1) ) / ( tf(t,D) + k1 · (1 − b + b · |D| / avgdl) )

IDF(t)  = ln( 1 + (N − n(t) + 0.5) / (n(t) + 0.5) )
```

| Symbol | Definition |
|---|---|
| `N` | number of chunks whose `version_id ∈ V` |
| `n(t)` | number of those chunks containing `t` |
| `tf(t,D)` | occurrences of `t` in `D` after analysis |
| `\|D\|` | `chunks.token_count` (analyzed tokens, stop words removed) |
| `avgdl` | mean `token_count` over chunks in `V` |
| `k1`, `b` | defaults `1.2` and `0.75`, configurable per organization |

- The IDF form is the non-negative variant used by Lucene (`ln(1 + …)`), so very common terms contribute a small positive amount rather than a negative one.
- Query terms are **deduplicated** (query term frequency is ignored), matching common BM25 practice for short queries. This is documented in the UI tooltip and in evaluation reports.
- A chunk must contain at least one query term to be a candidate.
- Scores are **not comparable across users or over time** (they depend on `V`). They are used for ranking and thresholds only; RRF consumes ranks, not raw scores.

### Analyzer (versioned)

`analyzer_v1`: Unicode NFKC → casefold → tokens matching `[\w]+` (keeps numbers such as `401k`, `30`) → drop tokens longer than 64 chars → remove English stop words (fixed list, versioned) → Snowball English stemmer (`snowballstemmer`, BSD-3-Clause). The same analyzer runs at index and query time. The analyzer version is stored with each version's postings; changing it requires a reindex job, and mixed versions are never scored together.

### Query shape (sketch)

```sql
WITH q(term) AS (SELECT DISTINCT unnest(:terms::text[])),   -- dedupe: repeated query terms are ignored
v AS (SELECT unnest(:authorized_versions::uuid[]) AS version_id),
corpus AS (
  SELECT count(*)::float AS n_docs, avg(c.token_count)::float AS avgdl
  FROM nexus.chunks c JOIN v USING (version_id)
  WHERE c.org_id = :org_id
),
df AS (
  SELECT ct.term, count(*)::float AS n_t
  FROM nexus.chunk_terms ct JOIN v USING (version_id) JOIN q USING (term)
  WHERE ct.org_id = :org_id
  GROUP BY ct.term
)
SELECT ct.chunk_id,
       sum( ln(1 + (corpus.n_docs - df.n_t + 0.5) / (df.n_t + 0.5))
            * (ct.tf * (:k1 + 1))
            / (ct.tf + :k1 * (1 - :b + :b * c.token_count / corpus.avgdl)) ) AS score
FROM nexus.chunk_terms ct
JOIN v USING (version_id)
JOIN df USING (term)
JOIN nexus.chunks c ON c.id = ct.chunk_id
CROSS JOIN corpus
WHERE ct.org_id = :org_id
GROUP BY ct.chunk_id
ORDER BY score DESC, ct.chunk_id   -- deterministic tie-break for reproducible evaluation
LIMIT :candidates;
```

The final implementation is validated against a pure-Python reference implementation of the formula above on fixed fixtures (scores equal within `1e-9`), plus hand-computed examples in the test suite.

## Consequences

- **Correct and explainable**: the trace can show `N`, `avgdl`, `n(t)`, `tf` and each term's contribution for any authorized result.
- **No cross-permission leakage through statistics**: test T-08 asserts a member's BM25 scores are unchanged when a confidential document they cannot read is added.
- **Transactional consistency**: postings are written in the same transaction as chunks and cascade-deleted with them; there is no second keyword index to keep in sync.
- **Cost**: storage roughly proportional to (distinct terms per chunk × chunks). Measured in Phase 4 against the Supabase Free 500 MB limit and reported in `free-tier-constraints.md`.
- **Performance must be measured.** Phase 5 acceptance includes a benchmark: p95 BM25 latency at 10k and 50k chunks on local Docker, with the numbers recorded. If it becomes the bottleneck, options in order: precomputed per-org statistics for orgs where `V` is the whole corpus, materialized `V` per request in a temp table, or a dedicated search engine with per-tenant indexes.
- Evaluation compares `dense`, `bm25`, `hybrid` and `hybrid_rerank` on the same golden set, with Recall@k, Precision@k, MRR and nDCG@k.

## Verification (Phase 0)

The SQL above was executed on PostgreSQL 16 by [`scripts/verify_bm25_sql.py`](../../scripts/verify_bm25_sql.py), which compares it with an independent Python implementation of the formula on 200 randomized queries over two synthetic tenants.

- The first draft of this query counted repeated query terms twice in `n(t)` (wrong scores for queries such as "leave leave policy"). Fixed with `SELECT DISTINCT` in `q`.
- Ordering by score alone made equal scores order nondeterministically. Fixed with `chunk_id` as tie-break.
- After the fixes: maximum absolute score difference `1.8e-15`; rankings identical; adding unauthorized and cross-tenant chunks containing every query term leaves all scores unchanged (T-08).

Phase 5 turns this script into permanent tests against the real schema and analyzer.

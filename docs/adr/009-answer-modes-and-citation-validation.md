# ADR-009: Answer modes and server-side citation validation

- Status: **Accepted** (Phase 0, evidence-only requirement confirmed by owner 2026-12-09)
- Phase: 6

## Context

The product must never present unsupported text as fact, never trust citation IDs produced by a model, and must work without any LLM API key.

## Decision

**Modes** (stored per message, always shown in the UI):

- `generated` — an LLM produced statements from authorized passages; each statement is labelled `fact` or `inference`.
- `evidence_only` — no generation provider configured or available. The response lists ranked authorized excerpts with citations and is labelled **"Evidence only — no AI-generated answer."** No prose is synthesized, paraphrased or summarized in this mode.
- `abstained` — fixed message plus a reason category (`no_evidence`, `insufficient_evidence`, `conflicting_evidence`, `validation_failed`). A permission-filtered miss uses the same category as no evidence.

**Sufficiency gate (deterministic, before generation)**: abstain if no candidate passes the configured score thresholds (rerank score if reranking is on, otherwise fused rank with per-retriever minimum scores), or if fewer than `min_supporting_passages` survive.

**Generation contract**: the server assigns markers `P1…Pn` to authorized passages and sends them inside per-request random boundary tokens. The model must return JSON matching a Pydantic schema: statements (`text`, `kind`, `markers`, `quotes`), conflicts, follow-ups, and `insufficient: bool`.

**Validation (deterministic, after generation)**:

1. Schema validation; on failure one retry, then `abstained / validation_failed`.
2. Every marker must exist in this request's passage map; unknown markers are removed.
3. Every quote must appear in the referenced passage after whitespace/Unicode normalization; the matched span becomes the citation's offsets.
4. A `fact` without at least one verified quote is downgraded to `inference` if it has a valid marker, otherwise dropped.
5. If more than `max_dropped_ratio` (default 0.3) of statements are dropped, or none remain, the answer becomes `abstained / validation_failed`.
6. Conflicts must cite at least two distinct verified passages; otherwise discarded. Conflicts are shown as "detected", never as verified contradictions.
7. Final access check on every cited chunk, then citations are persisted.

## Consequences

- The demo path works with zero API keys (evidence-only), and it is honest about it.
- Some correct model statements will be downgraded or dropped when quotes don't match exactly; this is measured (unsupported-claim rate, citation correctness) and tuned with evidence, never by weakening validation.

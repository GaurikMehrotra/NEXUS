"""Answer pipeline: retrieve -> sufficiency gate -> generate -> validate -> re-authorize.

The result is persisted by the caller; nothing here is trusted beyond what validation proves.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.answering.generator import Generator, GeneratorError
from app.answering.injection import detect, sanitize
from app.answering.prompt import build_prompt
from app.answering.validate import (
    Citation,
    PassageRef,
    Validated,
    parse_draft,
    validate_draft,
)
from app.core.ids import uuid7
from app.core.settings import Settings
from app.db.models import UsageEvent
from app.ingestion.embedding import Embedder
from app.ingestion.vectors import ChunkVectors
from app.retrieval.authorized import authorized_among
from app.retrieval.rerank import Reranker
from app.retrieval.service import Filters, Params, Passage, Strategy, search

EVIDENCE_ONLY_LABEL = "Evidence only — no AI-generated answer."

# Fixed text per reason. A permission-filtered miss and a genuinely absent answer take the
# same path ("no_evidence"), so the response never reveals which one happened (AZ-04).
ABSTENTION_TEXT = {
    "no_evidence": "I couldn't find anything in the documents you can access that answers this.",
    "insufficient_evidence": (
        "The documents you can access don't contain enough to answer this reliably."
    ),
    "conflicting_evidence": (
        "The documents you can access disagree on this, so I can't give a single answer."
    ),
    "validation_failed": (
        "I couldn't produce an answer whose claims could all be checked against the sources."
    ),
    "provider_unavailable": "The answer service is unavailable right now. Please try again.",
}


@dataclass
class AnswerResult:
    mode: str
    reason: str | None
    content: str
    answer: dict[str, Any]
    citations: list[Citation] = field(default_factory=list)
    trace_id: UUID | None = None
    provider: str | None = None
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    latency_ms: int = 0


def _passage_view(marker: str, p: Passage) -> dict[str, Any]:
    return {
        "marker": marker,
        "chunk_id": str(p.chunk_id),
        "document_id": str(p.document_id),
        "version_id": str(p.version_id),
        "title": p.document_title,
        "section_path": p.section_path,
        "page_start": p.page_start,
        "page_end": p.page_end,
    }


def abstain(reason: str, **extra: Any) -> AnswerResult:
    text = ABSTENTION_TEXT[reason]
    answer = {"mode": "abstained", "reason": reason, "message": text, "statements": []}
    return AnswerResult("abstained", reason, text, answer, **extra)


def _best_keyword_score(passages: list[Passage], strategy: Strategy) -> float | None:
    """The best raw BM25 score among the passages, or None if keyword retrieval found none.

    Dense retrieval always returns nearest neighbours, even for nonsense, and fused scores
    carry no absolute meaning; so the evidence gate is the keyword score in every strategy.
    Dense retrieval improves ranking but never turns "nothing matched" into an answer.
    """
    if strategy == "bm25":
        return passages[0].score if passages else None
    scores = [
        float(p.sources["bm25"]["score"])
        for p in passages
        if p.sources.get("bm25", {}).get("score") is not None
    ]
    return max(scores) if scores else None


def _sufficient(passages: list[Passage], strategy: Strategy, settings: Settings) -> bool:
    if len(passages) < settings.answer_min_supporting_passages:
        return False
    best = _best_keyword_score(passages, strategy)
    return best is not None and best >= settings.answer_min_bm25_score


async def _record_usage(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    request_id: str | None,
    generator: Generator,
    tokens: tuple[int, int],
    cost: Decimal,
    latency_ms: int,
) -> None:
    session.add(
        UsageEvent(
            id=uuid7(),
            org_id=org_id,
            user_id=user_id,
            request_id=request_id,
            kind="generation",
            provider=generator.provider,
            model=generator.model_id,
            input_tokens=tokens[0],
            output_tokens=tokens[1],
            cost_usd=cost,
            latency_ms=latency_ms,
        )
    )


def _cost(settings: Settings, tokens_in: int, tokens_out: int) -> Decimal:
    usd = (
        tokens_in * settings.generator_price_input_per_mtok
        + tokens_out * settings.generator_price_output_per_mtok
    ) / 1_000_000
    return Decimal(f"{usd:.6f}")


def _build_answer(
    validated: Validated, views: dict[str, dict[str, Any]], citations: list[Citation]
) -> dict[str, Any]:
    cited = {c.marker for c in citations}
    return {
        "mode": "generated",
        "statements": [
            {
                "text": s.text,
                "kind": s.kind,
                "downgraded": s.downgraded,
                "markers": s.markers,
                "citations": [
                    {"marker": c.marker, "quote_start": c.quote_start, "quote_end": c.quote_end}
                    for c in s.citations
                ],
            }
            for s in validated.statements
        ],
        "conflicts": [
            {"summary": c.summary, "label": c.label, "markers": c.markers}
            for c in validated.conflicts
        ],
        "follow_ups": validated.follow_ups,
        "passages": [v for m, v in views.items() if m in cited],
    }


def _citations(validated: Validated, passages: dict[str, PassageRef]) -> list[Citation]:
    seen: set[tuple[str, int | None, int | None, str]] = set()
    out: list[Citation] = []
    for s in validated.statements:
        for c in s.citations:
            key = (c.marker, c.quote_start, c.quote_end, c.support)
            if key not in seen:
                seen.add(key)
                out.append(c)
    for conflict in validated.conflicts:
        for m in conflict.markers:
            key = (m, None, None, "conflict")
            if key not in seen:
                seen.add(key)
                p = passages[m]
                out.append(
                    Citation(m, p.chunk_id, p.version_id, p.document_id, None, None, "conflict")
                )
    return out


async def generate_answer(
    session: AsyncSession,
    *,
    settings: Settings,
    generator: Generator | None,
    vectors: ChunkVectors | None,
    embedder: Embedder | None,
    reranker: Reranker | None,
    org_id: UUID,
    user_id: UUID,
    request_id: str | None,
    retrieval_query: str,
    question: str,
) -> AnswerResult:
    started = time.perf_counter()
    strategy: Strategy = "hybrid" if embedder is not None and vectors is not None else "bm25"
    outcome = await search(
        session,
        org_id=org_id,
        user_id=user_id,
        query=retrieval_query,
        strategy=strategy,
        top_k=settings.answer_top_k,
        params=Params(
            k1=settings.retrieval_k1,
            b=settings.retrieval_b,
            candidates=settings.retrieval_candidates,
            rrf_k=settings.retrieval_rrf_k,
        ),
        filters=Filters(),
        vectors=vectors,
        embedder=embedder,
        reranker=reranker,
    )
    passages = outcome.passages
    base: dict[str, Any] = {"trace_id": outcome.trace_id}

    def done(result: AnswerResult) -> AnswerResult:
        result.latency_ms = int((time.perf_counter() - started) * 1000)
        return result

    if not passages or _best_keyword_score(passages, outcome.strategy) is None:
        # No passage, or only dense neighbours with no keyword support: same answer as an
        # empty keyword result (and as a permission-filtered miss, AZ-04).
        return done(abstain("no_evidence", **base))
    if not _sufficient(passages, outcome.strategy, settings):
        return done(abstain("insufficient_evidence", **base))

    views = {f"P{i}": _passage_view(f"P{i}", p) for i, p in enumerate(passages, start=1)}
    refs = {
        f"P{i}": PassageRef(f"P{i}", p.chunk_id, p.version_id, p.document_id, p.text)
        for i, p in enumerate(passages, start=1)
    }

    if generator is None:
        answer: dict[str, Any] = {
            "mode": "evidence_only",
            "label": EVIDENCE_ONLY_LABEL,
            "statements": [],
            "passages": list(views.values()),
            "excerpts": [{"marker": m, "text": passages[i].text} for i, m in enumerate(views)],
        }
        cites = [
            Citation(r.marker, r.chunk_id, r.version_id, r.document_id, None, None, "excerpt")
            for r in refs.values()
        ]
        return done(AnswerResult("evidence_only", None, EVIDENCE_ONLY_LABEL, answer, cites, **base))

    built = build_prompt(question, [(m, views[m]["title"], refs[m].text) for m in refs])
    tokens_in = tokens_out = 0
    draft = None
    gen_started = time.perf_counter()
    try:
        for _attempt in range(2):  # one retry on malformed output (ADR-009)
            result = await generator.generate(
                built.system, built.user, max_tokens=settings.generator_max_output_tokens
            )
            tokens_in += result.input_tokens
            tokens_out += result.output_tokens
            draft = parse_draft(result.text)
            if draft is not None:
                break
    except GeneratorError:
        return done(
            abstain(
                "provider_unavailable",
                provider=generator.provider,
                model=generator.model_id,
                **base,
            )
        )
    finally:
        await _record_usage(
            session,
            org_id=org_id,
            user_id=user_id,
            request_id=request_id,
            generator=generator,
            tokens=(tokens_in, tokens_out),
            cost=_cost(settings, tokens_in, tokens_out),
            latency_ms=int((time.perf_counter() - gen_started) * 1000),
        )
    meta: dict[str, Any] = {
        "provider": generator.provider,
        "model": generator.model_id,
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "cost_usd": _cost(settings, tokens_in, tokens_out),
        **base,
    }
    if draft is None:
        return done(abstain("validation_failed", **meta))

    validated = validate_draft(draft, refs, max_dropped_ratio=settings.answer_max_dropped_ratio)
    # Final access check on every cited chunk, immediately before anything is stored.
    cited_versions = {c.version_id for s in validated.statements for c in s.citations}
    cited_versions |= {refs[m].version_id for c in validated.conflicts for m in c.markers}
    still = set(await authorized_among(session, user_id, org_id, list(cited_versions)))
    if still != cited_versions:
        refs = {m: r for m, r in refs.items() if r.version_id in still}
        validated = validate_draft(draft, refs, max_dropped_ratio=settings.answer_max_dropped_ratio)

    if validated.failure:
        return done(abstain(validated.failure, **meta))
    if validated.insufficient and not validated.statements:
        return done(abstain("insufficient_evidence", **meta))
    if validated.conflicts and not validated.statements:
        return done(abstain("conflicting_evidence", **meta))
    for statement in validated.statements:
        statement.text = sanitize(statement.text)
    for conflict in validated.conflicts:
        conflict.summary = sanitize(conflict.summary)
    validated.follow_ups = [sanitize(f) for f in validated.follow_ups]
    cites = _citations(validated, refs)
    answer = _build_answer(validated, views, cites)
    flagged = {m: detect(r.text) for m, r in refs.items() if detect(r.text)}
    if flagged:
        # A signal for administrators, never a trust decision: the controls above hold regardless.
        answer["security"] = {"flagged_passages": flagged}
    content = " ".join(s.text for s in validated.statements)
    return done(AnswerResult("generated", None, content, answer, cites, **meta))

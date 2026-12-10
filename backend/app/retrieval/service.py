"""Retrieval orchestration: retrieve, fuse, revalidate, dedupe, (rerank), trace.

Order of operations is the security contract:

1. retrievers return identifiers and scores only (no text);
2. candidates are fused by rank;
3. **revalidation**: the candidates are re-checked against the caller's authorized version
   set in the same transaction, and only then is passage text loaded;
4. a reranker (if any) sees only revalidated text.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.db.models import Organization, RetrievalTrace
from app.ingestion.embedding import Embedder
from app.ingestion.vectors import ChunkVectors
from app.retrieval.authorized import authorized_version_ids
from app.retrieval.bm25 import Hit, bm25_search
from app.retrieval.fusion import rrf
from app.retrieval.rerank import Reranker

Strategy = Literal["dense", "bm25", "hybrid", "hybrid_rerank"]


@dataclass(frozen=True)
class Params:
    k1: float
    b: float
    candidates: int
    rrf_k: int


@dataclass(frozen=True)
class Filters:
    collection_ids: list[UUID] = field(default_factory=list)
    document_ids: list[UUID] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    classifications: list[str] = field(default_factory=list)


@dataclass
class Passage:
    rank: int
    score: float
    chunk_id: UUID
    document_id: UUID
    version_id: UUID
    document_title: str
    kind: str
    section_path: list[str]
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int
    text: str
    sources: dict[str, Any]


@dataclass
class SearchOutcome:
    trace_id: UUID
    strategy: Strategy
    passages: list[Passage]
    stats: dict[str, Any]


def unavailable(what: str) -> ProblemError:
    return ProblemError(
        409,
        f"The {what} is not configured, so this strategy is unavailable.",
        type_="strategy-unavailable",
    )


_LOAD = text("""
SELECT c.id, c.document_id, c.version_id, c.kind::text AS kind, c.section_path,
       c.page_start, c.page_end, c.char_start, c.char_end, c.text, c.content_hash,
       d.title
FROM nexus.chunks c
JOIN nexus.authorized_versions_among(
  :user_id, :org_id, (SELECT array_agg(DISTINCT x.version_id) FROM nexus.chunks x
                      WHERE x.org_id = :org_id AND x.id = ANY(CAST(:ids AS uuid[])))
) v ON v.version_id = c.version_id
JOIN nexus.documents d ON d.id = c.document_id AND d.org_id = c.org_id
WHERE c.org_id = :org_id AND c.id = ANY(CAST(:ids AS uuid[]))
""")


async def search(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    query: str,
    strategy: Strategy,
    top_k: int,
    params: Params,
    filters: Filters,
    vectors: ChunkVectors | None,
    embedder: Embedder | None,
    reranker: Reranker | None,
) -> SearchOutcome:
    # Fail before doing any work if the strategy cannot run honestly.
    needs_dense = strategy in ("dense", "hybrid", "hybrid_rerank")
    if needs_dense and (embedder is None or vectors is None):
        raise unavailable("embedding model")
    if strategy == "hybrid_rerank" and reranker is None:
        raise unavailable("reranker")

    started = time.perf_counter()
    stats: dict[str, Any] = {}
    versions = await authorized_version_ids(session, user_id, org_id)
    rankings: dict[str, list[tuple[UUID, float]]] = {}

    if strategy in ("bm25", "hybrid", "hybrid_rerank"):
        result = await bm25_search(
            session,
            org_id=org_id,
            user_id=user_id,
            query=query,
            limit=params.candidates,
            k1=params.k1,
            b=params.b,
            document_ids=filters.document_ids,
            collection_ids=filters.collection_ids,
            tags=filters.tags,
            classifications=filters.classifications,
            version_ids=versions,
        )
        rankings["bm25"] = [(h.chunk_id, h.score) for h in result.hits]
        stats["bm25"] = {"terms": result.terms, **result.stats}
        stats["bm25"]["candidates"] = len(result.hits)

    if needs_dense:
        assert embedder is not None
        assert vectors is not None
        [vector] = await embedder.embed([query])
        found = await vectors.search(
            vector,
            org_id=org_id,
            version_ids=versions,
            document_ids=filters.document_ids or None,
            limit=params.candidates,
        )
        rankings["dense"] = found
        stats["dense"] = {"model": embedder.model_id, "candidates": len(found)}

    if len(rankings) > 1:
        fused = rrf([[c for c, _ in r] for r in rankings.values()], params.rrf_k)
    else:
        (only,) = rankings.values()
        fused = list(only)
    ranks = {
        name: {cid: i for i, (cid, _) in enumerate(r, start=1)} for name, r in rankings.items()
    }
    raw = {name: dict(r) for name, r in rankings.items()}

    # Revalidation: permissions are re-evaluated now; text is loaded only for survivors.
    rows = (
        await session.execute(
            _LOAD, {"user_id": user_id, "org_id": org_id, "ids": [c for c, _ in fused]}
        )
    ).all()
    by_id = {r.id: r for r in rows}
    stats["revalidation"] = {"candidates": len(fused), "dropped": len(fused) - len(by_id)}

    # Deduplicate identical passages (same content hash), keeping the best-ranked one.
    seen: set[bytes] = set()
    ordered: list[tuple[UUID, float]] = []
    for cid, score in fused:
        row = by_id.get(cid)
        if row is None or bytes(row.content_hash) in seen:
            continue
        seen.add(bytes(row.content_hash))
        ordered.append((cid, score))
    stats["deduplicated"] = len(by_id) - len(ordered)

    if strategy == "hybrid_rerank":
        assert reranker is not None
        pool = ordered[: params.candidates]
        scores = await reranker.rerank(query, [by_id[c].text for c, _ in pool])
        if len(scores) != len(pool):
            raise ProblemError(502, "The reranker returned an unexpected result.")
        raw["rerank"] = {cid: float(sc) for (cid, _), sc in zip(pool, scores, strict=True)}
        ordered = sorted(raw["rerank"].items(), key=lambda item: (-item[1], str(item[0])))
        ranks["rerank"] = {cid: i for i, (cid, _) in enumerate(ordered, start=1)}
        stats["rerank"] = {"model": reranker.model_id, "input": len(pool)}

    passages: list[Passage] = []
    for position, (cid, score) in enumerate(ordered[:top_k], start=1):
        r = by_id[cid]
        passages.append(
            Passage(
                rank=position,
                score=float(score),
                chunk_id=cid,
                document_id=r.document_id,
                version_id=r.version_id,
                document_title=r.title,
                kind=r.kind,
                section_path=list(r.section_path),
                page_start=r.page_start,
                page_end=r.page_end,
                char_start=r.char_start,
                char_end=r.char_end,
                text=r.text,
                sources={
                    name: {"rank": ranks[name].get(cid), "score": raw[name].get(cid)}
                    for name in raw
                    if cid in raw[name]
                },
            )
        )

    latency_ms = int((time.perf_counter() - started) * 1000)
    trace_id = uuid7()
    epoch = (await session.get(Organization, org_id)).acl_epoch  # type: ignore[union-attr]
    session.add(
        RetrievalTrace(
            id=trace_id,
            org_id=org_id,
            user_id=user_id,
            strategy=strategy,
            query_hash=hashlib.sha256(query.encode()).digest(),
            params={
                "k1": params.k1,
                "b": params.b,
                "candidates": params.candidates,
                "rrf_k": params.rrf_k,
                "top_k": top_k,
                "filters": {
                    "collection_ids": [str(i) for i in filters.collection_ids],
                    "document_ids": [str(i) for i in filters.document_ids],
                    "tags": filters.tags,
                    "classifications": filters.classifications,
                },
            },
            stats=stats,
            results=[
                {
                    "rank": p.rank,
                    "score": p.score,
                    "chunk_id": str(p.chunk_id),
                    "document_id": str(p.document_id),
                    "version_id": str(p.version_id),
                    "sources": p.sources,
                }
                for p in passages
            ],
            acl_epoch=epoch,
            latency_ms=latency_ms,
        )
    )
    await session.flush()
    stats["latency_ms"] = latency_ms
    return SearchOutcome(trace_id, strategy, passages, stats)


__all__ = ["Filters", "Hit", "Params", "Passage", "SearchOutcome", "Strategy", "search"]

"""Search and retrieval traces (Phase 5)."""

from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.api.common import InputModel
from app.auth.dependencies import Authenticated
from app.core.ratelimit import limiter
from app.db.models import RetrievalTrace
from app.orgs.access import forbidden, not_found, org_transaction
from app.retrieval.authorized import authorized_among
from app.retrieval.service import Filters, Params, Strategy, search

router = APIRouter(prefix="/orgs", tags=["retrieval"])

Ids = Annotated[list[UUID], Field(max_length=100)]


class SearchFilters(InputModel):
    collection_ids: Ids = Field(default_factory=list)
    document_ids: Ids = Field(default_factory=list)
    tags: Annotated[list[str], Field(max_length=20)] = Field(default_factory=list)
    classifications: Annotated[list[str], Field(max_length=4)] = Field(default_factory=list)

    @field_validator("classifications")
    @classmethod
    def _known(cls, values: list[str]) -> list[str]:
        allowed = {"public", "internal", "confidential", "restricted"}
        if not set(values) <= allowed:
            raise ValueError("unknown classification")
        return values


class ParamOverrides(InputModel):
    """Admin-only tuning knobs (validated ranges)."""

    k1: Annotated[float, Field(ge=0.0, le=3.0)] | None = None
    b: Annotated[float, Field(ge=0.0, le=1.0)] | None = None
    candidates: Annotated[int, Field(ge=1, le=200)] | None = None
    rrf_k: Annotated[int, Field(ge=1, le=1000)] | None = None


class SearchRequest(InputModel):
    query: Annotated[str, Field(min_length=1, max_length=1000)]
    strategy: Strategy | None = None
    top_k: Annotated[int, Field(ge=1, le=50)] = 10
    filters: SearchFilters = Field(default_factory=lambda: SearchFilters.model_validate({}))
    params: ParamOverrides | None = None

    @field_validator("query")
    @classmethod
    def _normalize(cls, value: str) -> str:
        value = " ".join(unicodedata.normalize("NFKC", value).split())
        if not value:
            raise ValueError("the query is empty")
        return value


class PassageOut(BaseModel):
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


class Degraded(BaseModel):
    """Why the requested strategy could not run and what ran instead."""

    requested: Strategy
    used: Strategy
    reason: Literal["index_incomplete", "embedding_unavailable"]
    model: str
    versions_without_vectors: int | None = None


class SearchOut(BaseModel):
    trace_id: UUID
    strategy: Strategy
    requested_strategy: Strategy
    degraded: Degraded | None = None
    passages: list[PassageOut]
    stats: dict[str, Any]


class TraceResult(BaseModel):
    rank: int
    score: float
    chunk_id: UUID
    document_id: UUID
    version_id: UUID
    sources: dict[str, Any]


class TraceOut(BaseModel):
    id: UUID
    user_id: UUID
    strategy: Strategy
    params: dict[str, Any]
    stats: dict[str, Any]
    results: list[TraceResult]
    hidden_results: int
    acl_epoch: int
    latency_ms: int
    created_at: datetime


@router.post("/{org_id}/search")
async def search_org(
    request: Request, user: Authenticated, org_id: UUID, body: SearchRequest
) -> SearchOut:
    resources = request.app.state.resources
    defaults = resources.settings
    limiter.check("search", user.id, limit=defaults.rate_limit_search_per_minute)
    async with org_transaction(request, user, org_id) as ctx:
        overrides = body.params.model_dump(exclude_none=True) if body.params else {}
        if overrides and not ctx.is_admin:
            raise forbidden("Only administrators may override retrieval parameters.")
        params = Params(
            k1=overrides.get("k1", defaults.retrieval_k1),
            b=overrides.get("b", defaults.retrieval_b),
            candidates=overrides.get("candidates", defaults.retrieval_candidates),
            rrf_k=overrides.get("rrf_k", defaults.retrieval_rrf_k),
        )
        strategy: Strategy = body.strategy or ("hybrid" if resources.embedder else "bm25")
        outcome = await search(
            ctx.session,
            org_id=org_id,
            user_id=user.id,
            query=body.query,
            strategy=strategy,
            top_k=body.top_k,
            params=params,
            filters=Filters(**body.filters.model_dump()),
            vectors=resources.chunk_vectors,
            embedder=resources.embedder,
            reranker=resources.reranker,
        )
        return SearchOut(
            trace_id=outcome.trace_id,
            strategy=outcome.strategy,
            requested_strategy=outcome.requested or outcome.strategy,
            degraded=Degraded(**outcome.degraded) if outcome.degraded else None,
            passages=[PassageOut(**vars(p)) for p in outcome.passages],
            stats=outcome.stats,
        )


@router.get("/{org_id}/retrieval/traces/{trace_id}")
async def get_trace(
    request: Request, user: Authenticated, org_id: UUID, trace_id: UUID
) -> TraceOut:
    """The requester's own trace, or any trace for admins. Results are filtered to what the
    *viewer* may read now, so a trace never reveals documents the viewer cannot see."""
    async with org_transaction(request, user, org_id) as ctx:
        trace = await ctx.session.scalar(
            select(RetrievalTrace).where(
                RetrievalTrace.org_id == org_id, RetrievalTrace.id == trace_id
            )
        )
        if trace is None or (trace.user_id != user.id and not ctx.is_admin):
            raise not_found("trace")
        wanted = list({UUID(r["version_id"]) for r in trace.results})
        allowed = {str(v) for v in await authorized_among(ctx.session, user.id, org_id, wanted)}
        visible = [r for r in trace.results if r["version_id"] in allowed]
        return TraceOut(
            id=trace.id,
            user_id=trace.user_id,
            strategy=trace.strategy,
            params=trace.params,
            stats=trace.stats,
            results=[TraceResult(**r) for r in visible],
            hidden_results=len(trace.results) - len(visible),
            acl_epoch=trace.acl_epoch,
            latency_ms=trace.latency_ms,
            created_at=trace.created_at,
        )

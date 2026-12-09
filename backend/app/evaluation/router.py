"""Evaluation runs (admin): run a golden set under every strategy and store the metrics."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.common import InputModel
from app.auth.dependencies import Authenticated
from app.core.ids import uuid7
from app.db.models import EvaluationRun
from app.evaluation.runner import DATASETS, load_dataset, run_evaluation, run_generation_eval
from app.orgs.access import Capability, not_found, org_transaction
from app.retrieval.service import Params

router = APIRouter(prefix="/orgs", tags=["evaluation"])


class RunRequest(InputModel):
    dataset: str = "acme-golden-v1"
    k: Annotated[int, Field(ge=1, le=50)] = 5


class RunOut(BaseModel):
    id: UUID
    dataset: str
    k: int
    params: dict[str, Any]
    results: dict[str, Any]
    created_at: datetime


def _out(run: EvaluationRun) -> RunOut:
    return RunOut(
        id=run.id,
        dataset=run.dataset,
        k=run.k,
        params=run.params,
        results=run.results,
        created_at=run.created_at,
    )


@router.post("/{org_id}/evaluations/runs", status_code=status.HTTP_201_CREATED)
async def create_run(
    request: Request, user: Authenticated, org_id: UUID, body: RunRequest
) -> RunOut:
    """Runs as the calling administrator, so results reflect what *that* user may read."""
    if body.dataset not in DATASETS:
        raise not_found("dataset")
    resources = request.app.state.resources
    settings = resources.settings
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        params = Params(
            k1=settings.retrieval_k1,
            b=settings.retrieval_b,
            candidates=settings.retrieval_candidates,
            rrf_k=settings.retrieval_rrf_k,
        )
        results = await run_evaluation(
            ctx.session,
            org_id=org_id,
            user_id=user.id,
            dataset=load_dataset(body.dataset),
            k=body.k,
            params=params,
            vectors=resources.chunk_vectors,
            embedder=resources.embedder,
            reranker=resources.reranker,
        )
        dataset_doc = load_dataset(body.dataset)
        if resources.generator is None:
            results["generation"] = {
                "status": "unavailable",
                "reason": "No generation model is configured; answers and cost are not measured.",
            }
        else:
            results["generation"] = await run_generation_eval(
                ctx.session,
                settings=settings,
                generator=resources.generator,
                vectors=resources.chunk_vectors,
                embedder=resources.embedder,
                reranker=resources.reranker,
                org_id=org_id,
                user_id=user.id,
                dataset=dataset_doc,
            )
        run = EvaluationRun(
            id=uuid7(),
            org_id=org_id,
            user_id=user.id,
            dataset=body.dataset,
            k=body.k,
            params={
                "k1": params.k1,
                "b": params.b,
                "candidates": params.candidates,
                "rrf_k": params.rrf_k,
            },
            results=results,
        )
        ctx.session.add(run)
        await ctx.session.flush()
        await ctx.session.refresh(run)
        return _out(run)


@router.get("/{org_id}/evaluations/runs")
async def list_runs(request: Request, user: Authenticated, org_id: UUID) -> list[RunOut]:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        rows = await ctx.session.scalars(
            select(EvaluationRun)
            .where(EvaluationRun.org_id == org_id)
            .order_by(EvaluationRun.created_at.desc())
            .limit(50)
        )
        return [_out(r) for r in rows]


@router.get("/{org_id}/evaluations/runs/{run_id}")
async def get_run(request: Request, user: Authenticated, org_id: UUID, run_id: UUID) -> RunOut:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        run = await ctx.session.scalar(
            select(EvaluationRun).where(EvaluationRun.org_id == org_id, EvaluationRun.id == run_id)
        )
        if run is None:
            raise not_found("evaluation run")
        return _out(run)

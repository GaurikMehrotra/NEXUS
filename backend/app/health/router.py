"""Liveness, readiness and build metadata endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from app.health.checks import ReadinessReport, run_checks

router = APIRouter(tags=["platform"])


class Liveness(BaseModel):
    status: Literal["alive"]


class Features(BaseModel):
    """Product capabilities. ``False`` means not implemented yet, never 'hidden'."""

    authentication: bool
    documents: bool
    retrieval: bool
    generation: bool
    reranking: bool


class Meta(BaseModel):
    name: Literal["nexus"]
    version: str
    git_sha: str
    environment: str
    features: Features


@router.get("/health/live", response_model=Liveness)
async def live() -> Liveness:
    """The process is running. Does not check dependencies."""
    return Liveness(status="alive")


@router.get(
    "/health/ready",
    response_model=ReadinessReport,
    responses={503: {"model": ReadinessReport, "description": "A dependency is unavailable"}},
)
async def ready(request: Request, response: Response) -> ReadinessReport:
    """Database (at the expected schema revision), vector store and object storage."""
    resources = request.app.state.resources
    report = await run_checks(resources.checks, resources.settings.health_check_timeout_seconds)
    response.headers["Cache-Control"] = "no-store"
    if report.status != "ready":
        response.status_code = 503
    return report


@router.get("/meta", response_model=Meta)
async def meta(request: Request) -> Meta:
    settings = request.app.state.resources.settings
    return Meta(
        name="nexus",
        version=settings.app_version,
        git_sha=settings.git_sha,
        environment=settings.env.value,
        features=Features(
            authentication=False,
            documents=False,
            retrieval=False,
            generation=False,
            reranking=False,
        ),
    )

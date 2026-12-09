"""Ingestion API: per-version processing status, reprocessing, structure, and the job queue."""

from __future__ import annotations

import hmac
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import select, update

from app.access import engine
from app.api.common import Page, decode_cursor, encode_cursor
from app.audit import service as audit
from app.auth.dependencies import Authenticated
from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.db.models import (
    Chunk,
    DocumentLifecycle,
    DocumentVersion,
    Job,
    JobStatus,
    Permission,
    PipelineStageRun,
    ProcessingStatus,
)
from app.jobs.queue import enqueue
from app.orgs.access import Capability, OrgSession, not_found, org_transaction

router = APIRouter(prefix="/orgs", tags=["ingestion"])
internal_router = APIRouter(prefix="/internal", tags=["internal"], include_in_schema=False)

_ACTIVE = (
    ProcessingStatus.QUEUED,
    ProcessingStatus.EXTRACTING,
    ProcessingStatus.CHUNKING,
    ProcessingStatus.EMBEDDING,
    ProcessingStatus.INDEXING,
    ProcessingStatus.VERIFYING,
)


class StageRunOut(BaseModel):
    stage: str
    attempt: int
    status: str
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    error_code: str | None
    metrics: dict[str, Any]


class JobOut(BaseModel):
    id: UUID
    kind: str
    status: str
    attempts: int
    max_attempts: int
    run_after: datetime
    last_error: str | None
    created_at: datetime
    finished_at: datetime | None


class ProcessingOut(BaseModel):
    version_id: UUID
    document_id: UUID
    status: str
    error_code: str | None
    page_count: int | None
    embedding_model: str | None
    completed_at: datetime | None
    stages: list[StageRunOut]
    job: JobOut | None


class ChunkOut(BaseModel):
    ordinal: int
    kind: str
    section_path: list[str]
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int
    token_count: int
    parent_ordinal: int | None
    text: str


def _job_out(job: Job) -> JobOut:
    return JobOut(
        id=job.id,
        kind=job.kind,
        status=job.status.value,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        run_after=job.run_after,
        last_error=job.last_error,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )


async def _version(ctx: OrgSession, document_id: UUID, version_id: UUID) -> DocumentVersion:
    version = await ctx.session.scalar(
        select(DocumentVersion).where(
            DocumentVersion.org_id == ctx.org_id,
            DocumentVersion.id == version_id,
            DocumentVersion.document_id == document_id,
        )
    )
    if version is None:
        raise not_found("version")
    return version


@router.get("/{org_id}/documents/{document_id}/versions/{version_id}/processing")
async def get_processing(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID, version_id: UUID
) -> ProcessingOut:
    async with org_transaction(request, user, org_id) as ctx:
        # Status carries no document content, so anyone who may see the document (readers
        # and managers, including admins who cannot read it) may follow its processing.
        await engine.load_document(ctx, document_id)
        version = await _version(ctx, document_id, version_id)
        runs = (
            await ctx.session.scalars(
                select(PipelineStageRun)
                .where(PipelineStageRun.org_id == org_id, PipelineStageRun.version_id == version_id)
                .order_by(PipelineStageRun.started_at, PipelineStageRun.id)
                .limit(200)
            )
        ).all()
        job = await ctx.session.scalar(
            select(Job)
            .where(
                Job.org_id == org_id,
                Job.payload["version_id"].astext == str(version_id),
                Job.kind.in_(("ingest_version", "reindex_version")),
            )
            .order_by(Job.created_at.desc())
            .limit(1)
        )
        return ProcessingOut(
            version_id=version.id,
            document_id=version.document_id,
            status=version.processing_status.value,
            error_code=version.error_code,
            page_count=version.page_count,
            embedding_model=version.embedding_model,
            completed_at=version.completed_at,
            stages=[
                StageRunOut(
                    stage=r.stage,
                    attempt=r.attempt,
                    status=r.status,
                    started_at=r.started_at,
                    finished_at=r.finished_at,
                    duration_ms=r.duration_ms,
                    error_code=r.error_code,
                    metrics=r.metrics,
                )
                for r in runs
            ],
            job=_job_out(job) if job else None,
        )


@router.post(
    "/{org_id}/documents/{document_id}/versions/{version_id}/reprocess",
    status_code=status.HTTP_202_ACCEPTED,
)
async def reprocess(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID, version_id: UUID
) -> dict[str, str]:
    async with org_transaction(request, user, org_id) as ctx:
        document, _ = await engine.load_document(ctx, document_id, Permission.MANAGE, lock=True)
        if document.lifecycle_status is not DocumentLifecycle.ACTIVE:
            raise ProblemError(409, "Only active documents can be reprocessed.")
        version = await _version(ctx, document_id, version_id)
        if version.processing_status in _ACTIVE:
            raise ProblemError(409, "This version is already being processed.")
        await ctx.session.execute(
            update(DocumentVersion)
            .where(DocumentVersion.org_id == org_id, DocumentVersion.id == version_id)
            .values(processing_status=ProcessingStatus.QUEUED, error_code=None)
        )
        await enqueue(
            ctx.session,
            org_id=org_id,
            kind="reindex_version",
            payload={"document_id": str(document_id), "version_id": str(version_id), "force": True},
            idempotency_key=f"reprocess:{version_id}:{uuid7()}",
        )
        await audit.record(
            ctx.session,
            actor_user_id=user.id,
            action="document.reprocess_requested",
            org_id=org_id,
            target_type="document_version",
            target_id=version_id,
            metadata={"document_id": str(document_id)},
        )
    return {"version_id": str(version_id), "status": "queued"}


@router.get("/{org_id}/documents/{document_id}/versions/{version_id}/structure")
async def get_structure(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    document_id: UUID,
    version_id: UUID,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Page[ChunkOut]:
    async with org_transaction(request, user, org_id) as ctx:
        await engine.load_document(ctx, document_id, Permission.READ)
        await _version(ctx, document_id, version_id)
        after = decode_cursor(cursor, [int])
        query = select(Chunk).where(Chunk.org_id == org_id, Chunk.version_id == version_id)
        if after:
            query = query.where(Chunk.ordinal > after[0])
        rows = list(
            (await ctx.session.scalars(query.order_by(Chunk.ordinal).limit(limit + 1))).all()
        )
        more = len(rows) > limit
        rows = rows[:limit]
        parent_ids = {r.parent_chunk_id for r in rows if r.parent_chunk_id}
        ordinals: dict[UUID, int] = {}
        if parent_ids:
            parents = await ctx.session.execute(
                select(Chunk.id, Chunk.ordinal).where(
                    Chunk.org_id == org_id, Chunk.id.in_(parent_ids)
                )
            )
            ordinals = {row[0]: row[1] for row in parents.all()}
        return Page(
            items=[
                ChunkOut(
                    ordinal=r.ordinal,
                    kind=r.kind.value,
                    section_path=list(r.section_path),
                    page_start=r.page_start,
                    page_end=r.page_end,
                    char_start=r.char_start,
                    char_end=r.char_end,
                    token_count=r.token_count,
                    parent_ordinal=ordinals.get(r.parent_chunk_id) if r.parent_chunk_id else None,
                    text=r.text,
                )
                for r in rows
            ],
            next_cursor=encode_cursor([rows[-1].ordinal]) if more else None,
        )


@router.get("/{org_id}/jobs")
async def list_jobs(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    job_status: Annotated[JobStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> Page[JobOut]:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        query = select(Job).where(Job.org_id == org_id)
        if job_status is not None:
            query = query.where(Job.status == job_status)
        after = decode_cursor(cursor, [datetime, UUID])
        if after:
            query = query.where(
                (Job.created_at < after[0]) | ((Job.created_at == after[0]) & (Job.id < after[1]))
            )
        rows = list(
            (
                await ctx.session.scalars(
                    query.order_by(Job.created_at.desc(), Job.id.desc()).limit(limit + 1)
                )
            ).all()
        )
        more = len(rows) > limit
        rows = rows[:limit]
        return Page(
            items=[_job_out(j) for j in rows],
            next_cursor=(
                encode_cursor([rows[-1].created_at.isoformat(), str(rows[-1].id)]) if more else None
            ),
        )


@router.post("/{org_id}/jobs/{job_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_job(request: Request, user: Authenticated, org_id: UUID, job_id: UUID) -> JobOut:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        job = await ctx.session.scalar(
            select(Job).where(Job.org_id == org_id, Job.id == job_id).with_for_update()
        )
        if job is None:
            raise not_found("job")
        if job.status is not JobStatus.DEAD:
            raise ProblemError(409, "Only dead jobs can be retried.")
        job.status = JobStatus.QUEUED
        job.attempts = 0
        job.last_error = None
        job.finished_at = None
        job.lease_owner = None
        job.lease_expires_at = None
        await ctx.session.flush()
        version_id = job.payload.get("version_id")
        if job.kind in ("ingest_version", "reindex_version") and version_id:
            await ctx.session.execute(
                update(DocumentVersion)
                .where(
                    DocumentVersion.org_id == org_id,
                    DocumentVersion.id == UUID(version_id),
                    DocumentVersion.processing_status == ProcessingStatus.FAILED,
                )
                .values(processing_status=ProcessingStatus.QUEUED, error_code=None)
            )
        await audit.record(
            ctx.session,
            actor_user_id=user.id,
            action="job.retried",
            org_id=org_id,
            target_type="job",
            target_id=job_id,
            metadata={"kind": job.kind},
        )
        return _job_out(job)


@internal_router.post("/jobs/drain")
async def drain_jobs(
    request: Request,
    x_drain_token: Annotated[str | None, Header()] = None,
) -> dict[str, int]:
    """Best-effort drain for platforms without a long-running worker (ADR-005)."""
    resources = request.app.state.resources
    expected = resources.settings.drain_token
    if expected is None or x_drain_token is None:
        raise ProblemError(404, "Not found.")
    if not hmac.compare_digest(x_drain_token.encode(), expected.get_secret_value().encode()):
        raise ProblemError(404, "Not found.")
    runtime = getattr(request.app.state, "worker_runtime", None)
    if runtime is None:
        raise ProblemError(503, "No worker is configured.")
    return {"ran": await runtime.worker.drain(limit=25)}

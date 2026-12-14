"""Ingestion API: per-version processing status, reprocessing, structure, and the job queue."""

from __future__ import annotations

import hmac
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select, text, update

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


# --- Embedding index status and staged (re)embedding (ADR-011) -------------------------------

# Searchable versions: the current version of each active document, once it is processed.
_COVERAGE = text("""
SELECT count(*) AS searchable,
       count(*) FILTER (WHERE EXISTS (
         SELECT 1 FROM nexus.version_embeddings e
         WHERE e.org_id = v.org_id AND e.version_id = v.id AND e.embedding_key = :key
       )) AS embedded
FROM nexus.documents d
JOIN nexus.document_versions v ON v.org_id = d.org_id AND v.id = d.current_version_id
WHERE d.org_id = :org_id AND d.lifecycle_status = 'active'
  AND v.processing_status IN ('completed', 'partially_processed')
""")

_MISSING = text("""
SELECT v.id AS version_id,
       EXISTS (
         SELECT 1 FROM nexus.jobs j
         WHERE j.org_id = v.org_id AND j.kind = 'embed_version'
           AND j.status IN ('queued', 'running')
           AND j.payload->>'version_id' = v.id::text
           AND j.payload->>'embedding_key' = :key
       ) AS pending
FROM nexus.documents d
JOIN nexus.document_versions v ON v.org_id = d.org_id AND v.id = d.current_version_id
WHERE d.org_id = :org_id AND d.lifecycle_status = 'active'
  AND v.processing_status IN ('completed', 'partially_processed')
  AND NOT EXISTS (
    SELECT 1 FROM nexus.version_embeddings e
    WHERE e.org_id = v.org_id AND e.version_id = v.id AND e.embedding_key = :key
  )
ORDER BY v.id
""")


class EmbeddingModelOut(BaseModel):
    provider: str
    model: str
    revision: str
    dimensions: int
    key: str
    collection: str


class EmbeddingIndexOut(BaseModel):
    embedding_key: str
    versions: int


class EmbeddingStatusOut(BaseModel):
    configured: EmbeddingModelOut | None
    searchable_versions: int
    embedded_versions: int
    pending_jobs: int
    failed_jobs: int
    ready: bool
    """True when every searchable version has vectors from the configured model, so dense
    retrieval runs; otherwise searches fall back to keyword retrieval and say so."""
    other_indexes: list[EmbeddingIndexOut]
    """Vectors recorded for other models (kept until an operator removes them)."""


class ReindexIn(BaseModel):
    limit: Annotated[int, Field(ge=1, le=5000)] = 500


class ReindexOut(BaseModel):
    queued: int
    already_pending: int
    remaining: int


def _embedder(request: Request) -> Any:
    return request.app.state.resources.embedder


async def _embedding_counts(ctx: OrgSession, org_id: UUID, key: str) -> dict[str, int]:
    row = (
        await ctx.session.execute(
            _COVERAGE,
            {"org_id": org_id, "key": key},
        )
    ).one()
    jobs = (
        await ctx.session.execute(
            text("""
                SELECT count(*) FILTER (WHERE status IN ('queued', 'running')) AS pending,
                       count(*) FILTER (WHERE status IN ('failed', 'dead')) AS failed
                FROM nexus.jobs
                WHERE org_id = :org_id AND kind = 'embed_version'
                  AND payload->>'embedding_key' = :key
            """),
            {"org_id": org_id, "key": key},
        )
    ).one()
    return {
        "searchable": row.searchable,
        "embedded": row.embedded,
        "pending": jobs.pending,
        "failed": jobs.failed,
    }


@router.get("/{org_id}/embeddings/status")
async def embedding_status(
    request: Request, user: Authenticated, org_id: UUID
) -> EmbeddingStatusOut:
    """Progress of the configured model's index for this organization (counts only)."""
    embedder = _embedder(request)
    vectors = request.app.state.resources.chunk_vectors
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        key = embedder.identity.key if embedder else ""
        counts = await _embedding_counts(ctx, org_id, key)
        others = (
            await ctx.session.execute(
                text("""
                    SELECT embedding_key, count(*) AS n FROM nexus.version_embeddings
                    WHERE org_id = :org_id AND embedding_key <> :key
                    GROUP BY embedding_key ORDER BY embedding_key
                """),
                {"org_id": org_id, "key": key},
            )
        ).all()
    configured = None
    if embedder is not None:
        i = embedder.identity
        configured = EmbeddingModelOut(
            provider=i.provider,
            model=i.model,
            revision=i.revision,
            dimensions=i.dimensions,
            key=i.key,
            collection=vectors.collection if vectors is not None else "",
        )
    return EmbeddingStatusOut(
        configured=configured,
        searchable_versions=counts["searchable"],
        embedded_versions=counts["embedded"] if embedder else 0,
        pending_jobs=counts["pending"] if embedder else 0,
        failed_jobs=counts["failed"] if embedder else 0,
        ready=embedder is not None and counts["embedded"] == counts["searchable"],
        other_indexes=[
            EmbeddingIndexOut(embedding_key=r.embedding_key, versions=r.n) for r in others
        ],
    )


@router.post("/{org_id}/embeddings/reindex", status_code=status.HTTP_202_ACCEPTED)
async def embedding_reindex(
    request: Request, user: Authenticated, org_id: UUID, body: ReindexIn | None = None
) -> ReindexOut:
    """Queue ``embed_version`` jobs for searchable versions that have no vectors from the
    configured model yet, in bounded batches (call again until ``remaining`` is 0). Versions
    with a pending job are not queued twice. Other models' collections are left untouched;
    searches use dense retrieval only once the configured model covers every version."""
    embedder = _embedder(request)
    if embedder is None:
        raise ProblemError(
            409,
            "No embedding model is configured, so there is nothing to index.",
            type_="strategy-unavailable",
        )
    limit = (body or ReindexIn()).limit
    key = embedder.identity.key
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        # Serialize concurrent reindex requests for this org so none double-queues.
        await ctx.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"embed-reindex:{org_id}"},
        )
        missing = (
            await ctx.session.execute(
                _MISSING,
                {"org_id": org_id, "key": key},
            )
        ).all()
        todo = [r.version_id for r in missing if not r.pending]
        batch = todo[:limit]
        for version_id in batch:
            await enqueue(
                ctx.session,
                org_id=org_id,
                kind="embed_version",
                payload={"version_id": str(version_id), "embedding_key": key},
                idempotency_key=f"embed:{key}:{version_id}:{uuid7()}",
                priority=200,  # after interactive ingestion
            )
        await audit.record(
            ctx.session,
            actor_user_id=user.id,
            action="embeddings.reindex_requested",
            org_id=org_id,
            metadata={"embedding_key": key, "queued": len(batch)},
        )
    return ReindexOut(
        queued=len(batch),
        already_pending=len(missing) - len(todo),
        remaining=len(todo) - len(batch),
    )

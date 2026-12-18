"""The ingestion pipeline: extract -> chunk -> embed -> index -> verify -> activate.

Every stage records its status, duration and a safe error code in ``pipeline_stage_runs``
and the version's ``processing_status`` (committed immediately, so the UI shows progress).

Guarantees
----------
* **Idempotent**: chunk IDs are deterministic and writes replace the version's rows, so a
  retry or a duplicate job converges on the same state.
* **The served version never changes until the new one is complete**: ``current_version_id``
  moves only in the final activation transaction, after verification (AZ-13).
* **Tenant isolation**: every transaction sets the organization of the job (RLS), and all
  vectors carry ``{org_id, document_id, version_id}``.
* **Permanent vs transient failures**: an unreadable file marks the version ``failed`` with a
  safe code and the job succeeds (the outcome is recorded). Infrastructure errors raise, so
  the queue retries with backoff; when attempts are exhausted the version is marked
  ``failed`` too.
* A document that is being deleted is never (re)indexed.
"""

from __future__ import annotations

import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from anyio import to_thread
from sqlalchemy import delete, insert, select, text, update

from app.core.ids import uuid7
from app.core.logging import get_logger
from app.core.settings import Settings
from app.db.models import (
    Chunk,
    ChunkKind,
    ChunkTerm,
    DocFormat,
    Document,
    DocumentLifecycle,
    DocumentVersion,
    PipelineStageRun,
    ProcessingStatus,
    VersionEmbedding,
)
from app.db.session import scoped_transaction
from app.ingestion.analyzer import ANALYZER_VERSION, term_frequencies
from app.ingestion.chunking import ChunkDraft, ChunkingConfig, chunk_document, chunk_id
from app.ingestion.embedding import Embedder, EmbeddingError, EmbeddingIdentity, validate_vectors
from app.ingestion.extractors import extract
from app.ingestion.model import ExtractedDocument, ExtractionError
from app.ingestion.vectors import ChunkVectors
from app.jobs.worker import JobContext, JobError
from app.providers.storage import ObjectStorage

_log = get_logger("nexus.ingest")
TERM_BATCH = 4000
EMBED_BATCH = 32
_TERMINAL = {ProcessingStatus.COMPLETED, ProcessingStatus.PARTIALLY_PROCESSED}


@dataclass(frozen=True)
class IngestDeps:
    settings: Settings
    storage: ObjectStorage
    vectors: ChunkVectors
    embedder: Embedder | None


class _RemovedError(Exception):
    """The document disappeared or is being deleted: stop quietly."""


class _VerificationError(Exception):
    pass


@dataclass
class _Target:
    version_id: UUID
    document_id: UUID
    version_no: int
    storage_key: str
    doc_format: DocFormat
    status: ProcessingStatus
    lifecycle: DocumentLifecycle


class _Stages:
    """Writes one ``pipeline_stage_runs`` row per stage, in its own short transaction."""

    def __init__(self, ctx: JobContext, version_id: UUID) -> None:
        self._ctx = ctx
        self._version_id = version_id

    @asynccontextmanager
    async def run(
        self, stage: str, status: ProcessingStatus | None
    ) -> AsyncIterator[dict[str, Any]]:
        run_id = uuid7()
        metrics: dict[str, Any] = {}
        async with scoped_transaction(self._ctx.sessions, org_id=self._ctx.org_id) as session:
            await session.execute(
                insert(PipelineStageRun).values(
                    id=run_id,
                    org_id=self._ctx.org_id,
                    version_id=self._version_id,
                    job_id=self._ctx.job.id,
                    stage=stage,
                    attempt=self._ctx.job.attempts,
                    status="running",
                )
            )
            if status is not None:
                await session.execute(
                    update(DocumentVersion)
                    .where(DocumentVersion.id == self._version_id)
                    .values(processing_status=status)
                )
        started = time.monotonic()
        outcome, code = "succeeded", None
        try:
            yield metrics
        except ExtractionError as error:
            outcome, code = "failed", error.code
            raise
        except BaseException as error:
            outcome, code = "failed", type(error).__name__
            raise
        finally:
            if metrics.get("skipped"):
                outcome = "skipped" if outcome == "succeeded" else outcome
            async with scoped_transaction(self._ctx.sessions, org_id=self._ctx.org_id) as session:
                await session.execute(
                    update(PipelineStageRun)
                    .where(PipelineStageRun.id == run_id)
                    .values(
                        status=outcome,
                        finished_at=text("now()"),
                        duration_ms=int((time.monotonic() - started) * 1000),
                        error_code=code,
                        metrics=metrics,
                    )
                )


async def _load_target(ctx: JobContext, version_id: UUID) -> _Target | None:
    async with scoped_transaction(ctx.sessions, org_id=ctx.org_id) as session:
        row = (
            await session.execute(
                select(
                    DocumentVersion.document_id,
                    DocumentVersion.version_no,
                    DocumentVersion.storage_key,
                    DocumentVersion.detected_format,
                    DocumentVersion.processing_status,
                    Document.lifecycle_status,
                )
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(DocumentVersion.id == version_id)
            )
        ).first()
    if row is None:
        return None
    return _Target(version_id, *row)


async def _set_status(
    ctx: JobContext,
    version_id: UUID,
    status: ProcessingStatus,
    *,
    error_code: str | None = None,
) -> None:
    async with scoped_transaction(ctx.sessions, org_id=ctx.org_id) as session:
        values: dict[str, Any] = {"processing_status": status, "error_code": error_code}
        await session.execute(
            update(DocumentVersion).where(DocumentVersion.id == version_id).values(**values)
        )


def _extract_sync(path: Path, target: _Target, settings: Settings) -> ExtractedDocument:
    return extract(
        path,
        target.doc_format,
        max_chars=settings.max_extracted_chars,
        max_pdf_pages=settings.max_pdf_pages,
    )


def _analyze_sync(
    document: ExtractedDocument, config: ChunkingConfig
) -> tuple[list[ChunkDraft], list[dict[str, int]]]:
    _, drafts = chunk_document(document, config)
    return drafts, [dict(term_frequencies(d.text)[0]) for d in drafts]


async def _write_chunks(
    ctx: JobContext,
    target: _Target,
    drafts: list[ChunkDraft],
    terms: list[dict[str, int]],
) -> None:
    """Replace the version's chunks and postings in one transaction."""
    org_id = ctx.org_id
    async with scoped_transaction(ctx.sessions, org_id=org_id) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"ingest:{target.version_id}"},
        )
        lifecycle = (
            await session.execute(
                select(Document.lifecycle_status)
                .where(Document.id == target.document_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if lifecycle is None or lifecycle in {
            DocumentLifecycle.DELETING,
            DocumentLifecycle.DELETED,
        }:
            raise _RemovedError
        await session.execute(delete(Chunk).where(Chunk.version_id == target.version_id))
        ids = [chunk_id(target.version_id, d.ordinal) for d in drafts]
        for i in range(0, len(drafts), 500):
            await session.execute(
                insert(Chunk),
                [
                    {
                        "id": ids[d.ordinal],
                        "org_id": org_id,
                        "document_id": target.document_id,
                        "version_id": target.version_id,
                        "parent_chunk_id": ids[d.parent_index]
                        if d.parent_index is not None
                        else None,
                        "ordinal": d.ordinal,
                        "kind": ChunkKind(d.kind),
                        "text": d.text,
                        "section_path": list(d.section_path),
                        "page_start": d.page_start,
                        "page_end": d.page_end,
                        "char_start": d.char_start,
                        "char_end": d.char_end,
                        "token_count": d.token_count,
                        "content_hash": d.content_hash,
                    }
                    for d in drafts[i : i + 500]
                ],
            )
        rows = [
            {
                "org_id": org_id,
                "chunk_id": ids[d.ordinal],
                "version_id": target.version_id,
                "term": term,
                "tf": tf,
            }
            for d, counts in zip(drafts, terms, strict=True)
            for term, tf in counts.items()
        ]
        for i in range(0, len(rows), TERM_BATCH):
            await session.execute(insert(ChunkTerm), rows[i : i + TERM_BATCH])


async def _verify(
    ctx: JobContext, target: _Target, drafts: list[ChunkDraft], deps: IngestDeps, embedded: bool
) -> dict[str, int]:
    async with scoped_transaction(ctx.sessions, org_id=ctx.org_id) as session:
        chunk_count = (
            await session.execute(
                select(text("count(*)"))
                .select_from(Chunk)
                .where(Chunk.version_id == target.version_id)
            )
        ).scalar_one()
        with_terms = (
            await session.execute(
                select(text("count(DISTINCT chunk_id)"))
                .select_from(ChunkTerm)
                .where(ChunkTerm.version_id == target.version_id)
            )
        ).scalar_one()
    expected_with_terms = sum(1 for d in drafts if d.token_count > 0)
    if chunk_count != len(drafts) or with_terms != expected_with_terms:
        raise _VerificationError("postgres_counts_differ")
    vectors = 0
    if embedded:
        vectors = await deps.vectors.count_version(target.version_id)
        if vectors != len(drafts):
            raise _VerificationError("vector_counts_differ")
    return {"chunks": chunk_count, "chunks_with_terms": with_terms, "vectors": vectors}


async def _activate(
    ctx: JobContext,
    target: _Target,
    *,
    status: ProcessingStatus,
    meta: dict[str, Any],
    config: ChunkingConfig,
    page_count: int | None,
    embedding: EmbeddingIdentity | None,
    chunk_count: int,
) -> list[UUID]:
    """Mark the version complete and move the document's current pointer, atomically.

    Returns the IDs of superseded versions whose index data was removed.
    """
    async with scoped_transaction(ctx.sessions, org_id=ctx.org_id) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"ingest:{target.version_id}"},
        )
        lifecycle = (
            await session.execute(
                select(Document.lifecycle_status)
                .where(Document.id == target.document_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if lifecycle is None or lifecycle in {
            DocumentLifecycle.DELETING,
            DocumentLifecycle.DELETED,
        }:
            raise _RemovedError
        await session.execute(
            update(DocumentVersion)
            .where(DocumentVersion.id == target.version_id)
            .values(
                processing_status=status,
                error_code=None,
                completed_at=text("now()"),
                extraction_meta=meta,
                chunking_config={**config.snapshot(), "analyzer": ANALYZER_VERSION},
                page_count=page_count,
                embedding_model=embedding.model if embedding else None,
            )
        )
        if embedding is not None:
            await record_embedding(session, ctx.org_id, target.version_id, embedding, chunk_count)
        # Only a newer version replaces the one being served.
        await session.execute(
            text("""
                UPDATE nexus.documents d SET current_version_id = :v, updated_at = now()
                 WHERE d.id = :doc AND (
                   d.current_version_id IS NULL OR
                   (SELECT version_no FROM nexus.document_versions
                     WHERE id = d.current_version_id) < :no)
            """),
            {"v": target.version_id, "doc": target.document_id, "no": target.version_no},
        )
        current = (
            await session.execute(
                select(Document.current_version_id).where(Document.id == target.document_id)
            )
        ).scalar_one()
        # Older versions are no longer retrievable: drop their chunks, postings and vectors.
        stale = (
            (
                await session.execute(
                    select(Chunk.version_id)
                    .where(Chunk.document_id == target.document_id, Chunk.version_id != current)
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        if stale:
            await session.execute(delete(Chunk).where(Chunk.version_id.in_(stale)))
            await session.execute(
                delete(VersionEmbedding).where(VersionEmbedding.version_id.in_(stale))
            )
        return list(stale)


async def record_embedding(
    session: Any, org_id: UUID, version_id: UUID, identity: EmbeddingIdentity, chunk_count: int
) -> None:
    """Record (or refresh) that the version's vectors are stored for ``identity``."""
    await session.execute(
        text("""
            INSERT INTO nexus.version_embeddings
              (org_id, version_id, embedding_key, provider, model, model_revision, dimensions,
               format_version, chunk_count)
            VALUES (:org, :version, :key, :provider, :model, :revision, :dims, :fmt, :chunks)
            ON CONFLICT (version_id, embedding_key) DO UPDATE
              SET chunk_count = EXCLUDED.chunk_count, embedded_at = now()
        """),
        {
            "org": org_id,
            "version": version_id,
            "key": identity.key,
            "provider": identity.provider,
            "model": identity.model,
            "revision": identity.revision,
            "dims": identity.dimensions,
            "fmt": identity.format_version,
            "chunks": chunk_count,
        },
    )


async def _forget_embeddings(ctx: JobContext, version_id: UUID) -> None:
    async with scoped_transaction(ctx.sessions, org_id=ctx.org_id) as session:
        await session.execute(
            delete(VersionEmbedding).where(VersionEmbedding.version_id == version_id)
        )


async def ingest_version(ctx: JobContext, deps: IngestDeps) -> None:
    """Job handler for ``ingest_version`` and ``reindex_version``."""
    try:
        version_id = UUID(str(ctx.job.payload["version_id"]))
    except (KeyError, ValueError) as error:
        raise JobError("bad_payload", "missing version_id", retryable=False) from error
    force = bool(ctx.job.payload.get("force")) or ctx.job.kind == "reindex_version"

    target = await _load_target(ctx, version_id)
    if target is None or target.lifecycle in {
        DocumentLifecycle.DELETING,
        DocumentLifecycle.DELETED,
    }:
        _log.info("ingest_skipped_removed", version_id=str(version_id))
        return
    if target.status in _TERMINAL and not force:
        _log.info("ingest_skipped_done", version_id=str(version_id))
        return

    stages = _Stages(ctx, version_id)
    settings = deps.settings
    config = ChunkingConfig(
        settings.chunk_target_tokens, settings.chunk_max_tokens, settings.chunk_overlap_tokens
    )
    try:
        async with stages.run("extract", ProcessingStatus.EXTRACTING) as metrics:
            with tempfile.TemporaryDirectory(prefix="nexus-ingest-") as directory:
                path = Path(directory) / "source"
                try:
                    await deps.storage.get(target.storage_key, path)
                except FileNotFoundError as error:
                    raise ExtractionError("object_missing", "the stored file is missing") from error
                document = await to_thread.run_sync(_extract_sync, path, target, settings)
            metrics.update(document.meta)

        async with stages.run("chunk", ProcessingStatus.CHUNKING) as metrics:
            drafts, terms = await to_thread.run_sync(_analyze_sync, document, config)
            metrics.update(chunks=len(drafts), terms=sum(len(t) for t in terms))

        vectors: list[list[float]] = []
        embedded = deps.embedder is not None
        async with stages.run("embed", ProcessingStatus.EMBEDDING) as metrics:
            if deps.embedder is None:
                metrics.update(skipped=True, reason="embedding_not_configured")
            else:
                started = time.perf_counter()
                texts = [d.text for d in drafts]
                for i in range(0, len(texts), EMBED_BATCH):
                    batch = texts[i : i + EMBED_BATCH]
                    vectors.extend(
                        validate_vectors(
                            await deps.embedder.embed_documents(batch),
                            count=len(batch),
                            dimensions=deps.embedder.dimensions,
                        )
                    )
                counter = getattr(deps.embedder, "count_truncated", None)
                metrics.update(
                    truncated_inputs=counter(texts) if counter else None,
                    vectors=len(vectors),
                    model=deps.embedder.model_id,
                    embedding_key=deps.embedder.identity.key,
                    embed_ms=round((time.perf_counter() - started) * 1000, 1),
                )

        async with stages.run("index", ProcessingStatus.INDEXING) as metrics:
            await _write_chunks(ctx, target, drafts, terms)
            # The chunks were rewritten: vectors of this version in any model's collection
            # (and the records saying they exist) are stale until re-embedded.
            await _forget_embeddings(ctx, version_id)
            await deps.vectors.delete_version(version_id)
            if deps.embedder is not None:
                await deps.vectors.ensure_collection()
                await deps.vectors.replace_version(
                    org_id=ctx.org_id,
                    document_id=target.document_id,
                    version_id=version_id,
                    points=[
                        (chunk_id(version_id, d.ordinal), v)
                        for d, v in zip(drafts, vectors, strict=True)
                    ],
                )
            metrics.update(chunks=len(drafts))

        async with stages.run("verify", ProcessingStatus.VERIFYING) as metrics:
            metrics.update(await _verify(ctx, target, drafts, deps, embedded))

        final = ProcessingStatus.COMPLETED if embedded else ProcessingStatus.PARTIALLY_PROCESSED
        async with stages.run("activate", None) as metrics:
            stale = await _activate(
                ctx,
                target,
                status=final,
                meta=document.meta,
                config=config,
                page_count=document.page_count,
                embedding=deps.embedder.identity if deps.embedder else None,
                chunk_count=len(drafts),
            )
            metrics.update(superseded_versions=len(stale))
        for old in stale:
            await deps.vectors.delete_version(old)
    except _RemovedError:
        _log.info("ingest_aborted_document_removed", version_id=str(version_id))
    except ExtractionError as error:
        # The file itself cannot be processed: record it on the version; retrying cannot help.
        await _set_status(ctx, version_id, ProcessingStatus.FAILED, error_code=error.code)
        _log.warning("ingest_failed_permanently", version_id=str(version_id), code=error.code)
    except Exception as error:
        exhausted = ctx.job.attempts >= ctx.job.max_attempts
        await _set_status(
            ctx,
            version_id,
            ProcessingStatus.FAILED if exhausted else ProcessingStatus.QUEUED,
            error_code="processing_failed" if exhausted else None,
        )
        if isinstance(error, _VerificationError):
            raise JobError("verification_failed", str(error)) from error
        if isinstance(error, EmbeddingError):
            # Retryable (an outage passes); the version is never marked processed meanwhile.
            # Only the code is stored: provider messages are not persisted.
            raise JobError("embedding_failed") from error
        raise

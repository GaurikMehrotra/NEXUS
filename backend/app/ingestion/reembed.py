"""Embed-only reindexing (ADR-011): ``embed_version`` jobs.

Used when the corpus must be (re)embedded without re-extracting or re-chunking: enabling a
model on a keyword-only corpus, or switching models. The job reads the version's stored chunk
text from PostgreSQL, embeds it with the *configured* model, writes the vectors into that
model's own collection (other models' collections are not touched, so the previous index
survives a migration), verifies the count and only then records the version as embedded for
that model. Re-running it is safe: point IDs are deterministic, so a re-run overwrites rather
than duplicates.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import delete, select, text, update

from app.core.logging import get_logger
from app.db.models import Chunk, Document, DocumentLifecycle, DocumentVersion, VersionEmbedding
from app.db.models import ProcessingStatus as Status
from app.db.session import scoped_transaction
from app.ingestion.chunking import chunk_id
from app.ingestion.embedding import EmbeddingError, validate_vectors
from app.ingestion.pipeline import EMBED_BATCH, IngestDeps, record_embedding
from app.jobs.worker import JobContext, JobError

_log = get_logger("nexus.reembed")
SEARCHABLE = (Status.COMPLETED, Status.PARTIALLY_PROCESSED)


def _fingerprint(rows: Iterable[tuple[int, bytes]]) -> str:
    """Identifies the exact chunk set (ordinal and content hash) that was embedded."""
    digest = hashlib.sha256()
    for ordinal, content_hash in rows:
        digest.update(ordinal.to_bytes(8, "big") + bytes(content_hash))
    return digest.hexdigest()


async def _chunk_fingerprint(session: object, version_id: UUID) -> str:
    rows = await session.execute(  # type: ignore[attr-defined]
        select(Chunk.ordinal, Chunk.content_hash)
        .where(Chunk.version_id == version_id)
        .order_by(Chunk.ordinal)
    )
    return _fingerprint((r.ordinal, r.content_hash) for r in rows)


async def _load(ctx: JobContext, version_id: UUID) -> tuple[UUID, list[tuple[int, str]], str]:
    """(document_id, (ordinal, text) in order, fingerprint of the chunk set)."""
    async with scoped_transaction(ctx.sessions, org_id=ctx.org_id) as session:
        row = (
            await session.execute(
                select(
                    DocumentVersion.document_id,
                    DocumentVersion.processing_status,
                    Document.lifecycle_status,
                    Document.current_version_id,
                )
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(DocumentVersion.id == version_id)
            )
        ).one_or_none()
        if (
            row is None
            or row.lifecycle_status is not DocumentLifecycle.ACTIVE
            or row.current_version_id != version_id
            or row.processing_status not in SEARCHABLE
        ):
            raise _SkipError
        rows = (
            await session.execute(
                select(Chunk.ordinal, Chunk.text, Chunk.content_hash)
                .where(Chunk.version_id == version_id)
                .order_by(Chunk.ordinal)
            )
        ).all()
        chunks = [(r.ordinal, r.text) for r in rows]
        fingerprint = _fingerprint((r.ordinal, r.content_hash) for r in rows)
    return row.document_id, chunks, fingerprint


class _SkipError(Exception):
    pass


async def embed_version(ctx: JobContext, deps: IngestDeps) -> None:
    try:
        version_id = UUID(str(ctx.job.payload["version_id"]))
        wanted = str(ctx.job.payload["embedding_key"])
    except (KeyError, ValueError) as error:
        raise JobError("bad_payload", "version_id and embedding_key", retryable=False) from error
    embedder = deps.embedder
    if embedder is None:
        raise JobError("embedding_not_configured", retryable=False)
    identity = embedder.identity
    if wanted != identity.key:
        # Queued for another model: never write one model's vectors under another's name.
        raise JobError("embedding_model_changed", f"queued for {wanted}", retryable=False)
    try:
        document_id, chunks, fingerprint = await _load(ctx, version_id)
    except _SkipError:
        _log.info("embed_skipped_not_searchable", version_id=str(version_id))
        return
    texts = [t for _, t in chunks]
    # No "already done" shortcut: the reindex endpoint enqueues only versions without a record,
    # and a retry after a concurrent reprocess must overwrite whatever vectors it left behind.

    vectors: list[list[float]] = []
    try:
        for i in range(0, len(texts), EMBED_BATCH):
            batch = texts[i : i + EMBED_BATCH]
            vectors.extend(
                validate_vectors(
                    await embedder.embed_documents(batch),
                    count=len(batch),
                    dimensions=identity.dimensions,
                )
            )
    except EmbeddingError as error:
        raise JobError("embedding_failed") from error
    await deps.vectors.ensure_collection()
    await deps.vectors.replace_version(
        org_id=ctx.org_id,
        document_id=document_id,
        version_id=version_id,
        points=[(chunk_id(version_id, o), v) for (o, _), v in zip(chunks, vectors, strict=True)],
    )
    stored = await deps.vectors.count_version(version_id)
    if stored != len(texts):
        raise JobError("verification_failed", f"{stored} of {len(texts)} vectors stored")

    changed = False
    async with scoped_transaction(ctx.sessions, org_id=ctx.org_id) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"ingest:{version_id}"},
        )
        status = await session.scalar(
            select(DocumentVersion.processing_status).where(DocumentVersion.id == version_id)
        )
        if status not in SEARCHABLE or await _chunk_fingerprint(session, version_id) != fingerprint:
            # The version was reprocessed while we embedded, and our upsert may have
            # overwritten its fresh vectors. Withdraw the record so dense retrieval degrades
            # to keyword (never serves stale vectors); the retry embeds the current chunks.
            await session.execute(
                delete(VersionEmbedding).where(
                    VersionEmbedding.version_id == version_id,
                    VersionEmbedding.embedding_key == identity.key,
                )
            )
            changed = True
        else:
            await record_embedding(session, ctx.org_id, version_id, identity, len(texts))
            await session.execute(
                update(DocumentVersion)
                .where(
                    DocumentVersion.id == version_id,
                    DocumentVersion.processing_status == Status.PARTIALLY_PROCESSED,
                )
                .values(processing_status=Status.COMPLETED)
            )
            await session.execute(
                update(DocumentVersion)
                .where(DocumentVersion.id == version_id)
                .values(embedding_model=identity.model)
            )
    if changed:
        raise JobError("chunks_changed", "the version was reprocessed meanwhile")
    _log.info("embed_version_done", version_id=str(version_id), vectors=len(texts))

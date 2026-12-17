"""Permanent deletion of a document (``purge_document`` job).

The API tombstones the document (``deleting``, invisible to everyone) and enqueues this job in
one transaction. The purge then removes, in order, everything that could still expose the
content, **verifying each step** before the database rows go:

1. vectors in ``nexus.chunk_embeddings`` (by ``document_id``, every model),
2. stored objects of every version,
3. verification: no vectors left and no object left (otherwise the job fails and retries),
4. in one transaction: chunks and postings (cascade), stage runs, grants, elevations, the
   versions and finally the document row, plus an audit event.

Every step is idempotent, so a retry after any failure converges. Audit events keep only IDs.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, select, text

from app.audit import service as audit
from app.core.logging import get_logger
from app.db.models import (
    AccessElevation,
    AccessGrant,
    Document,
    DocumentLifecycle,
    DocumentVersion,
)
from app.db.session import scoped_transaction
from app.ingestion.vectors import ChunkVectors
from app.jobs.worker import JobContext, JobError
from app.providers.storage import ObjectStorage

_log = get_logger("nexus.purge")


async def purge_document(ctx: JobContext, storage: ObjectStorage, vectors: ChunkVectors) -> None:
    try:
        document_id = UUID(str(ctx.job.payload["document_id"]))
    except (KeyError, ValueError) as error:
        raise JobError("bad_payload", "missing document_id", retryable=False) from error

    async with scoped_transaction(ctx.sessions, org_id=ctx.org_id) as session:
        lifecycle = (
            await session.execute(
                select(Document.lifecycle_status).where(Document.id == document_id)
            )
        ).scalar_one_or_none()
        keys = (
            (
                await session.execute(
                    select(DocumentVersion.storage_key).where(
                        DocumentVersion.document_id == document_id
                    )
                )
            )
            .scalars()
            .all()
        )
    if lifecycle is None:
        return  # already purged: idempotent
    if lifecycle is not DocumentLifecycle.DELETING:
        # Never purge a document that was not tombstoned by an explicit delete request.
        raise JobError("not_tombstoned", "the document is not being deleted", retryable=False)

    await vectors.delete_document(ctx.org_id, document_id)
    for key in keys:
        await storage.delete(key)

    leftover_vectors = await vectors.count_document(ctx.org_id, document_id)
    leftover_objects = [key for key in keys if await storage.exists(key)]
    if leftover_vectors or leftover_objects:
        raise JobError(
            "purge_verification_failed",
            f"{leftover_vectors} vectors and {len(leftover_objects)} objects remain",
        )

    requested_by = ctx.job.payload.get("requested_by")
    async with scoped_transaction(ctx.sessions, org_id=ctx.org_id) as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"purge:{document_id}"},
        )
        await session.execute(
            text("UPDATE nexus.documents SET current_version_id = NULL WHERE id = :d"),
            {"d": document_id},
        )
        await session.execute(delete(AccessGrant).where(AccessGrant.document_id == document_id))
        await session.execute(
            delete(AccessElevation).where(AccessElevation.document_id == document_id)
        )
        # Versions cascade to chunks, postings and stage runs.
        await session.execute(
            delete(DocumentVersion).where(DocumentVersion.document_id == document_id)
        )
        await session.execute(delete(Document).where(Document.id == document_id))
        await audit.record(
            session,
            actor_user_id=None,
            org_id=ctx.org_id,
            action="document.purged",
            target_type="document",
            target_id=document_id,
            metadata={
                "versions": len(keys),
                "requested_by": str(requested_by) if requested_by else None,
            },
        )
    _log.info("document_purged", document_id=str(document_id), versions=len(keys))

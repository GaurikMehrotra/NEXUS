"""Chunk vectors in PostgreSQL with pgvector (ADR-008, ADR-011, ADR-012).

Table ``nexus.chunk_embeddings`` holds one row per (chunk, embedding model identity): the
vector plus ``{org_id, document_id, version_id}``. No text is copied; chunk text stays in
``nexus.chunks``. Row-level security isolates organizations like every other tenant table, and
the foreign key to ``nexus.chunks`` deletes a chunk's vectors with the chunk.

Every row carries the full model identity key (``provider:model@revision:dims:vN``) and its
dimension, enforced by a check constraint. Queries always select one key, so vectors from
different models are never mixed, even when their dimensions match. Rows of other models stay
until an operator removes them (a model switch never deletes the previous index).

Search is exact (no approximate index): it scans only the vectors of versions the caller may
read, so a permission filter can never cause an approximate index to return too few results.
See ADR-012 for the scale at which an HNSW index would be added."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import text

from app.db.engine import SessionFactory
from app.db.session import scoped_transaction

if TYPE_CHECKING:
    from app.ingestion.embedding import EmbeddingIdentity

INSERT_BATCH = 128
TABLE = "nexus.chunk_embeddings"

_INSERT = text(f"""
INSERT INTO {TABLE}
  (org_id, chunk_id, document_id, version_id, embedding_key, dimensions, embedding)
VALUES (:org, :chunk, :doc, :version, :key, :dims,
        CAST(CAST(:embedding AS text) AS extensions.vector))
""")  # noqa: S608 - constant table name, values are bound parameters
_DELETE_VERSION_KEY = text(
    f"DELETE FROM {TABLE} WHERE org_id = :org AND version_id = :version AND embedding_key = :key"  # noqa: S608
)
_DELETE_VERSION = text(f"DELETE FROM {TABLE} WHERE org_id = :org AND version_id = :version")  # noqa: S608
_DELETE_DOCUMENT = text(f"DELETE FROM {TABLE} WHERE org_id = :org AND document_id = :doc")  # noqa: S608
_COUNT_VERSION = text(
    f"SELECT count(*) FROM {TABLE} "  # noqa: S608
    "WHERE org_id = :org AND version_id = :version AND embedding_key = :key"
)
_COUNT_DOCUMENT = text(f"SELECT count(*) FROM {TABLE} WHERE org_id = :org AND document_id = :doc")  # noqa: S608
_SEARCH = """
SELECT e.chunk_id, 1 - (e.embedding OPERATOR(extensions.<=>) q.v) AS score
  FROM {table} e,
       (SELECT CAST(CAST(:query AS text) AS extensions.vector) AS v) q
 WHERE e.org_id = :org AND e.embedding_key = :key AND e.dimensions = :dims
   AND e.version_id = ANY(CAST(:versions AS uuid[])) {documents}
 ORDER BY e.embedding OPERATOR(extensions.<=>) q.v, e.chunk_id
 LIMIT :limit
"""
_CUSTOM_PLAN = text("SET LOCAL plan_cache_mode = force_custom_plan")
_SEARCH_ALL = text(_SEARCH.format(table=TABLE, documents=""))
_SEARCH_DOCUMENTS = text(
    _SEARCH.format(table=TABLE, documents="AND e.document_id = ANY(CAST(:documents AS uuid[]))")
)


class VectorIdentityError(RuntimeError):
    """A vector does not match the configured model (wrong dimension or no model)."""


def to_pgvector(vector: Sequence[float]) -> str:
    """pgvector's text form. Non-finite values are refused (pgvector rejects them too)."""
    if not all(math.isfinite(v) for v in vector):
        raise VectorIdentityError("refusing a vector with non-finite values")
    return "[" + ",".join(repr(float(v)) for v in vector) + "]"


class ChunkVectors:
    """Vectors of the configured embedding model; deletes and counts span every model."""

    def __init__(self, sessions: SessionFactory, identity: EmbeddingIdentity | None) -> None:
        self._sessions = sessions
        self.identity = identity
        self.store = f"postgres:{TABLE}"

    def _require(self) -> EmbeddingIdentity:
        if self.identity is None:
            raise VectorIdentityError("no embedding model is configured")
        return self.identity

    def _check_dimension(self, vector: Sequence[float], identity: EmbeddingIdentity) -> None:
        if len(vector) != identity.dimensions:
            raise VectorIdentityError(
                f"refusing a {len(vector)}-dimension vector for {identity.key}"
            )

    async def replace_version(
        self,
        *,
        org_id: UUID,
        document_id: UUID,
        version_id: UUID,
        points: Sequence[tuple[UUID, Sequence[float]]],
    ) -> None:
        """Replace the version's vectors for the configured model, in one transaction."""
        identity = self._require()
        for _, vector in points:
            self._check_dimension(vector, identity)
        rows = [
            {
                "org": org_id,
                "chunk": chunk,
                "doc": document_id,
                "version": version_id,
                "key": identity.key,
                "dims": identity.dimensions,
                "embedding": to_pgvector(vector),
            }
            for chunk, vector in points
        ]
        async with scoped_transaction(self._sessions, org_id=org_id) as session:
            await session.execute(
                _DELETE_VERSION_KEY, {"org": org_id, "version": version_id, "key": identity.key}
            )
            for i in range(0, len(rows), INSERT_BATCH):
                await session.execute(_INSERT, rows[i : i + INSERT_BATCH])

    async def delete_version(self, org_id: UUID, version_id: UUID) -> None:
        """Remove the version's vectors of every model (no stale vectors)."""
        async with scoped_transaction(self._sessions, org_id=org_id) as session:
            await session.execute(_DELETE_VERSION, {"org": org_id, "version": version_id})

    async def delete_document(self, org_id: UUID, document_id: UUID) -> None:
        async with scoped_transaction(self._sessions, org_id=org_id) as session:
            await session.execute(_DELETE_DOCUMENT, {"org": org_id, "doc": document_id})

    async def search(
        self,
        vector: Sequence[float],
        *,
        org_id: UUID,
        version_ids: Sequence[UUID],
        document_ids: Sequence[UUID] | None = None,
        limit: int,
    ) -> list[tuple[UUID, float]]:
        """Nearest chunks within ``version_ids`` of one organization: (chunk_id, cosine)."""
        identity = self._require()
        if not version_ids:
            return []
        self._check_dimension(vector, identity)
        params = {
            "query": to_pgvector(vector),
            "org": org_id,
            "key": identity.key,
            "dims": identity.dimensions,
            "versions": list(version_ids),
            "limit": limit,
        }
        statement = _SEARCH_ALL
        if document_ids:
            statement = _SEARCH_DOCUMENTS
            params["documents"] = list(document_ids)
        async with scoped_transaction(self._sessions, org_id=org_id) as session:
            # A cached generic plan cannot use the version list and the query vector well
            # (measured: ~30 ms becomes 1.2-1.5 s once PostgreSQL switches to it after a few
            # executions on one connection). Plan each search for its actual values.
            await session.execute(_CUSTOM_PLAN)
            rows = (await session.execute(statement, params)).all()
        return [(row.chunk_id, float(row.score)) for row in rows]

    async def count_version(self, org_id: UUID, version_id: UUID) -> int:
        """The version's vectors for the configured model."""
        identity = self._require()
        async with scoped_transaction(self._sessions, org_id=org_id) as session:
            count = await session.scalar(
                _COUNT_VERSION, {"org": org_id, "version": version_id, "key": identity.key}
            )
        return int(count or 0)

    async def count_document(self, org_id: UUID, document_id: UUID) -> int:
        """The document's vectors of every model (purge verification)."""
        async with scoped_transaction(self._sessions, org_id=org_id) as session:
            count = await session.scalar(_COUNT_DOCUMENT, {"org": org_id, "doc": document_id})
        return int(count or 0)

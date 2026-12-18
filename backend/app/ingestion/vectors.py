"""Qdrant access for chunk vectors (ADR-008, ADR-011): vector plus
``{org_id, document_id, version_id}`` only. No text is stored in Qdrant.

Each embedding model has its own collection, ``<prefix>_<model suffix>`` (for example
``nexus_chunks_bge_small_384``), created with the model's identity in the collection metadata.
A collection whose identity or vector parameters differ from the configured model is refused:
vectors from different models are never mixed, even when their dimensions match."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING
from uuid import UUID

from qdrant_client import AsyncQdrantClient, models

if TYPE_CHECKING:
    from app.ingestion.embedding import EmbeddingIdentity

UPSERT_BATCH = 128
METADATA_KEY = "nexus_embedding"


class VectorIdentityError(RuntimeError):
    """The Qdrant collection belongs to another model or has the wrong parameters."""


class ChunkVectors:
    def __init__(
        self, client: AsyncQdrantClient, prefix: str, identity: EmbeddingIdentity | None
    ) -> None:
        self._client = client
        self._prefix = prefix
        self.identity = identity
        self.collection = f"{prefix}_{identity.collection_suffix}" if identity else None

    def _require(self) -> tuple[str, EmbeddingIdentity]:
        if self.collection is None or self.identity is None:
            raise VectorIdentityError("no embedding model is configured")
        return self.collection, self.identity

    async def ensure_collection(self) -> None:
        """Create the model's collection, or check that the existing one is the model's."""
        collection, identity = self._require()
        if not await self._client.collection_exists(collection):
            await self._client.create_collection(
                collection,
                vectors_config=models.VectorParams(
                    size=identity.dimensions, distance=models.Distance.COSINE
                ),
                metadata={METADATA_KEY: identity.as_metadata()},
            )
            for field in ("org_id", "document_id", "version_id"):
                await self._client.create_payload_index(
                    collection, field, models.PayloadSchemaType.KEYWORD
                )
            return
        await self.validate()

    async def validate(self) -> bool:
        """False if the collection does not exist yet; raises if it belongs to another model."""
        collection, identity = self._require()
        if not await self._client.collection_exists(collection):
            return False
        info = await self._client.get_collection(collection)
        params = info.config.params.vectors
        size = getattr(params, "size", None)
        distance = getattr(params, "distance", None)
        stored = (info.config.metadata or {}).get(METADATA_KEY) or {}
        if size != identity.dimensions or distance != models.Distance.COSINE:
            raise VectorIdentityError(
                f"Qdrant collection {collection} has size={size} distance={distance}; "
                f"{identity.model} needs size={identity.dimensions} distance=Cosine"
            )
        if stored.get("key") != identity.key:
            built_for = stored.get("key") or "an unknown model"
            raise VectorIdentityError(
                f"Qdrant collection {collection} was built for {built_for}, not {identity.key}; "
                "it will not be reused. Use another NEXUS_QDRANT_COLLECTION prefix or remove "
                "that collection, then reindex"
            )
        return True

    async def _family(self) -> list[str]:
        """Every NEXUS chunk collection under this prefix, whatever its model."""
        names = [c.name for c in (await self._client.get_collections()).collections]
        return [n for n in names if n == self._prefix or n.startswith(f"{self._prefix}_")]

    @staticmethod
    def _filter(field: str, value: UUID) -> models.Filter:
        return models.Filter(
            must=[models.FieldCondition(key=field, match=models.MatchValue(value=str(value)))]
        )

    async def replace_version(
        self,
        *,
        org_id: UUID,
        document_id: UUID,
        version_id: UUID,
        points: Sequence[tuple[UUID, Sequence[float]]],
    ) -> None:
        """Delete the version's points, then upsert ``points`` (idempotent per version)."""
        collection, identity = self._require()
        for _, vector in points:
            if len(vector) != identity.dimensions:
                raise VectorIdentityError(
                    f"refusing a {len(vector)}-dimension vector for {identity.key}"
                )
        await self._delete(collection, self._filter("version_id", version_id))
        payload = {
            "org_id": str(org_id),
            "document_id": str(document_id),
            "version_id": str(version_id),
        }
        for i in range(0, len(points), UPSERT_BATCH):
            batch = points[i : i + UPSERT_BATCH]
            await self._client.upsert(
                collection,
                points=[
                    models.PointStruct(id=str(pid), vector=list(vector), payload=payload)
                    for pid, vector in batch
                ],
                wait=True,
            )

    async def _delete(self, collection: str, flt: models.Filter) -> None:
        await self._client.delete(
            collection, points_selector=models.FilterSelector(filter=flt), wait=True
        )

    async def delete_version(self, version_id: UUID) -> None:
        """Remove the version's vectors from every model's collection (no stale vectors)."""
        for collection in await self._family():
            await self._delete(collection, self._filter("version_id", version_id))

    async def delete_document(self, document_id: UUID) -> None:
        for collection in await self._family():
            await self._delete(collection, self._filter("document_id", document_id))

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
        if not version_ids or not await self._exists():
            return []
        collection, identity = self._require()
        if len(vector) != identity.dimensions:
            raise VectorIdentityError("query vector has the wrong dimension")
        must: list[models.Condition] = [
            models.FieldCondition(key="org_id", match=models.MatchValue(value=str(org_id))),
            models.FieldCondition(
                key="version_id", match=models.MatchAny(any=[str(v) for v in version_ids])
            ),
        ]
        if document_ids:
            must.append(
                models.FieldCondition(
                    key="document_id", match=models.MatchAny(any=[str(d) for d in document_ids])
                )
            )
        response = await self._client.query_points(
            collection, query=list(vector), query_filter=models.Filter(must=must), limit=limit
        )
        return [(UUID(str(p.id)), float(p.score)) for p in response.points]

    async def count_version(self, version_id: UUID) -> int:
        return await self._count(self._filter("version_id", version_id))

    async def count_document(self, document_id: UUID) -> int:
        """Vectors of the document across every model's collection (purge verification)."""
        total = 0
        for collection in await self._family():
            flt = self._filter("document_id", document_id)
            total += (await self._client.count(collection, count_filter=flt, exact=True)).count
        return total

    async def _count(self, flt: models.Filter) -> int:
        if not await self._exists():
            return 0
        collection, _ = self._require()
        return (await self._client.count(collection, count_filter=flt, exact=True)).count

    async def _exists(self) -> bool:
        return self.collection is not None and await self._client.collection_exists(self.collection)

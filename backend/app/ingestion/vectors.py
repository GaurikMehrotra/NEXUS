"""Qdrant access for chunk vectors (ADR-008): vector plus ``{org_id, document_id, version_id}``
only. No text is stored in Qdrant."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from qdrant_client import AsyncQdrantClient, models

UPSERT_BATCH = 128


class ChunkVectors:
    def __init__(self, client: AsyncQdrantClient, collection: str) -> None:
        self._client = client
        self._collection = collection

    async def ensure_collection(self, dimensions: int) -> None:
        existing = {c.name for c in (await self._client.get_collections()).collections}
        if self._collection not in existing:
            await self._client.create_collection(
                self._collection,
                vectors_config=models.VectorParams(
                    size=dimensions, distance=models.Distance.COSINE
                ),
            )
            for field in ("org_id", "document_id", "version_id"):
                await self._client.create_payload_index(
                    self._collection, field, models.PayloadSchemaType.KEYWORD
                )
            return
        info = await self._client.get_collection(self._collection)
        size = info.config.params.vectors.size  # type: ignore[union-attr]
        if size != dimensions:
            raise RuntimeError(
                f"Qdrant collection {self._collection} has {size} dimensions, expected {dimensions}"
            )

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
        await self.delete_version(version_id)
        payload = {
            "org_id": str(org_id),
            "document_id": str(document_id),
            "version_id": str(version_id),
        }
        for i in range(0, len(points), UPSERT_BATCH):
            batch = points[i : i + UPSERT_BATCH]
            await self._client.upsert(
                self._collection,
                points=[
                    models.PointStruct(id=str(pid), vector=list(vector), payload=payload)
                    for pid, vector in batch
                ],
                wait=True,
            )

    async def delete_version(self, version_id: UUID) -> None:
        if await self._exists():
            await self._client.delete(
                self._collection,
                points_selector=models.FilterSelector(
                    filter=self._filter("version_id", version_id)
                ),
                wait=True,
            )

    async def delete_document(self, document_id: UUID) -> None:
        if await self._exists():
            await self._client.delete(
                self._collection,
                points_selector=models.FilterSelector(
                    filter=self._filter("document_id", document_id)
                ),
                wait=True,
            )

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
            self._collection, query=list(vector), query_filter=models.Filter(must=must), limit=limit
        )
        return [(UUID(str(p.id)), float(p.score)) for p in response.points]

    async def count_version(self, version_id: UUID) -> int:
        return await self._count(self._filter("version_id", version_id))

    async def count_document(self, document_id: UUID) -> int:
        return await self._count(self._filter("document_id", document_id))

    async def _count(self, flt: models.Filter) -> int:
        if not await self._exists():
            return 0
        return (await self._client.count(self._collection, count_filter=flt, exact=True)).count

    async def _exists(self) -> bool:
        return await self._client.collection_exists(self._collection)

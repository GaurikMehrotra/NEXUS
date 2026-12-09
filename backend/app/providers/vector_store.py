"""Qdrant connection (dense vector index). Collections arrive in Phase 4."""

from __future__ import annotations

import warnings
from typing import Protocol

from qdrant_client import AsyncQdrantClient

from app.core.settings import Settings


class VectorStore(Protocol):
    async def check(self) -> None:
        """Raise if the vector store is unreachable or rejects our credentials."""

    async def close(self) -> None: ...


class QdrantVectorStore:
    def __init__(self, settings: Settings) -> None:
        with warnings.catch_warnings():
            if not settings.is_production:
                # Local containers use plain HTTP. Production requires https://
                # (enforced in settings), so the warning cannot be hidden there.
                warnings.filterwarnings(
                    "ignore", message="Api key is used with an insecure connection"
                )
            self._client = AsyncQdrantClient(
                url=str(settings.qdrant_url),
                api_key=(
                    settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
                ),
                timeout=max(1, int(settings.health_check_timeout_seconds)),
                check_compatibility=False,  # avoid a version probe on every startup
            )

    @property
    def client(self) -> AsyncQdrantClient:
        return self._client

    async def check(self) -> None:
        await self._client.get_collections()

    async def close(self) -> None:
        await self._client.close()

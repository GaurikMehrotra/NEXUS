"""Embedding provider interface (ADR-010).

No model is bundled or downloaded by default: ``embedding_provider="none"`` indexes keywords
only and versions end ``partially_processed``. A concrete provider is added only after the
owner approves the exact model (publisher, license, size, runtime).
"""

from __future__ import annotations

from typing import Protocol

from app.core.settings import Settings


class Embedder(Protocol):
    @property
    def model_id(self) -> str:
        """Stable identifier stored with each indexed version."""

    @property
    def dimensions(self) -> int: ...

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """One vector per text, in order. Raises on failure (the job is retried)."""


def build_embedder(settings: Settings) -> Embedder | None:
    if settings.embedding_provider == "none":
        return None
    # The local provider is added once the model has been approved (Phase 4 hand-off).
    raise NotImplementedError(
        "NEXUS_EMBEDDING_PROVIDER=local requires an approved model adapter; none is installed"
    )

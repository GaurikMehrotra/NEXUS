"""Reranker interface. Rerankers only ever receive passages that passed revalidation."""

from __future__ import annotations

from typing import Protocol


class Reranker(Protocol):
    @property
    def model_id(self) -> str: ...

    async def rerank(self, query: str, passages: list[str]) -> list[float]:
        """One relevance score per passage, in order (higher is better)."""

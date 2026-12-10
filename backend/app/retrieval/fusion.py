"""Reciprocal rank fusion (rank based: raw scores of different retrievers are never mixed)."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

RRF_K = 60


def rrf(rankings: Sequence[Sequence[UUID]], k: int = RRF_K) -> list[tuple[UUID, float]]:
    """Fuse ranked lists of chunk IDs. Ties break by chunk ID for reproducibility."""
    scores: dict[UUID, float] = {}
    for ranking in rankings:
        for position, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + position)
    return sorted(scores.items(), key=lambda item: (-item[1], str(item[0])))

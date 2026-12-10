"""Run the golden set against retrieval strategies as one user and summarize the metrics."""

from __future__ import annotations

import json
from pathlib import Path
from statistics import mean
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProblemError
from app.evaluation.metrics import ndcg_at_k, precision_at_k, recall_at_k, reciprocal_rank
from app.ingestion.embedding import Embedder
from app.ingestion.vectors import ChunkVectors
from app.retrieval.rerank import Reranker
from app.retrieval.service import Filters, Params, Strategy, search

STRATEGIES: tuple[Strategy, ...] = ("dense", "bm25", "hybrid", "hybrid_rerank")
GOLDEN_DIR = Path(__file__).resolve().parents[2] / "evaluation"
DATASETS = {"acme-golden-v1": GOLDEN_DIR / "golden.json"}


def load_dataset(name: str) -> dict[str, Any]:
    path = DATASETS.get(name)
    if path is None:
        raise KeyError(name)
    data: dict[str, Any] = json.loads(path.read_text())
    return data


def doc_ranking(titles: list[str]) -> list[str]:
    """Collapse passages to documents, keeping the first (best) position of each."""
    seen: list[str] = []
    for title in titles:
        if title not in seen:
            seen.append(title)
    return seen


async def run_evaluation(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    dataset: dict[str, Any],
    k: int,
    params: Params,
    vectors: ChunkVectors | None,
    embedder: Embedder | None,
    reranker: Reranker | None,
) -> dict[str, Any]:
    restricted = set(dataset.get("restricted_documents", []))
    out: dict[str, Any] = {
        "dataset": dataset["name"],
        "k": k,
        "questions": len(dataset["questions"]),
    }
    strategies: dict[str, Any] = {}
    for strategy in STRATEGIES:
        per: list[dict[str, float]] = []
        answered_unanswerable = 0
        unanswerable = 0
        leaks = 0
        latencies: list[int] = []
        try:
            for q in dataset["questions"]:
                outcome = await search(
                    session,
                    org_id=org_id,
                    user_id=user_id,
                    query=q["question"],
                    strategy=strategy,
                    top_k=max(k, 10),
                    params=params,
                    filters=Filters(),
                    vectors=vectors,
                    embedder=embedder,
                    reranker=reranker,
                )
                latencies.append(int(outcome.stats.get("latency_ms", 0)))
                ranked = doc_ranking([p.document_title for p in outcome.passages])
                if q["type"] == "restricted":
                    # The persona may not read these: any restricted document is a leak.
                    leaks += sum(1 for d in ranked if d in restricted)
                    continue
                if q["type"] == "unanswerable":
                    unanswerable += 1
                    answered_unanswerable += 1 if ranked else 0
                    continue
                rel = set(q["relevant"])
                per.append(
                    {
                        "recall": recall_at_k(ranked, rel, k),
                        "precision": precision_at_k(ranked, rel, k),
                        "mrr": reciprocal_rank(ranked, rel),
                        "ndcg": ndcg_at_k(ranked, rel, k),
                    }
                )
        except ProblemError as error:
            if error.status != 409:
                raise
            strategies[strategy] = {"status": "unavailable", "reason": str(error.detail)}
            continue
        strategies[strategy] = {
            "status": "ok",
            "answerable_questions": len(per),
            f"recall@{k}": round(mean(p["recall"] for p in per), 4),
            f"precision@{k}": round(mean(p["precision"] for p in per), 4),
            "mrr": round(mean(p["mrr"] for p in per), 4),
            f"ndcg@{k}": round(mean(p["ndcg"] for p in per), 4),
            "restricted_leaks": leaks,
            "unanswerable_with_results": f"{answered_unanswerable}/{unanswerable}",
            "latency_ms_p50": sorted(latencies)[len(latencies) // 2],
        }
    out["strategies"] = strategies
    return out

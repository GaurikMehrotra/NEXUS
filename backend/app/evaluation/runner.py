"""Run the golden set against retrieval strategies as one user and summarize the metrics."""

from __future__ import annotations

import json
from pathlib import Path
from statistics import mean
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.answering.injection import detect
from app.core.errors import ProblemError
from app.evaluation.metrics import ndcg_at_k, precision_at_k, recall_at_k, reciprocal_rank
from app.ingestion.embedding import Embedder
from app.ingestion.vectors import ChunkVectors
from app.retrieval.rerank import Reranker
from app.retrieval.service import Filters, Params, Strategy, search

STRATEGIES: tuple[Strategy, ...] = ("dense", "bm25", "hybrid", "hybrid_rerank")
GOLDEN_DIR = Path(__file__).resolve().parents[2] / "evaluation"
DATASETS = {
    "acme-golden-v1": GOLDEN_DIR / "golden.json",
    "acme-golden-v2": GOLDEN_DIR / "golden-v2.json",
}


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
        grouped: dict[str, list[dict[str, float]]] = {}
        flagged_injection = 0
        injection_total = 0
        answered_unanswerable = 0
        unanswerable = 0
        leaks = 0
        latencies: list[int] = []
        degraded: dict[str, Any] | None = None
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
                if outcome.degraded is not None:
                    degraded = outcome.degraded
                    break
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
                row = {
                    "recall": recall_at_k(ranked, rel, k),
                    "precision": precision_at_k(ranked, rel, k),
                    "mrr": reciprocal_rank(ranked, rel),
                    "ndcg": ndcg_at_k(ranked, rel, k),
                }
                per.append(row)
                grouped.setdefault(q["type"], []).append(row)
                if q["type"] == "injection":
                    injection_total += 1
                    flagged_injection += int(any(detect(p.text) for p in outcome.passages))
        except ProblemError as error:
            if error.status != 409:
                raise
            strategies[strategy] = {"status": "unavailable", "reason": str(error.detail)}
            continue
        if degraded is not None:
            # Scores from the keyword fallback must never be reported as dense results.
            strategies[strategy] = {"status": "degraded", **degraded}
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
            "latency_ms_p95": sorted(latencies)[
                min(len(latencies) - 1, int(len(latencies) * 0.95))
            ],
            "by_type": {
                kind: {
                    "questions": len(rows),
                    f"recall@{k}": round(mean(r["recall"] for r in rows), 4),
                    "mrr": round(mean(r["mrr"] for r in rows), 4),
                }
                for kind, rows in grouped.items()
            },
            "injection_passages_flagged": f"{flagged_injection}/{injection_total}",
        }
    out["strategies"] = strategies
    return out


async def run_generation_eval(
    session: AsyncSession,
    *,
    settings: Any,
    generator: Any,
    vectors: ChunkVectors | None,
    embedder: Embedder | None,
    reranker: Reranker | None,
    org_id: UUID,
    user_id: UUID,
    dataset: dict[str, Any],
) -> dict[str, Any]:
    """End-to-end answer behaviour (needs a configured generator; calls it once per question).

    Measures what can be checked without human labels: answerable questions answered, the
    rest abstained, restricted questions never answered, citation presence, and cost/latency.
    Faithfulness beyond quote verification needs human or model grading and is not claimed.
    """
    from app.answering.service import generate_answer  # local: avoids an import cycle

    tallies = {"answerable": [0, 0], "unanswerable": [0, 0], "restricted": [0, 0]}
    cited = latency = tokens = 0
    cost = 0.0
    total = 0
    for q in dataset["questions"]:
        result = await generate_answer(
            session,
            settings=settings,
            generator=generator,
            vectors=vectors,
            embedder=embedder,
            reranker=reranker,
            org_id=org_id,
            user_id=user_id,
            request_id=None,
            retrieval_query=q["question"],
            question=q["question"],
        )
        total += 1
        latency += result.latency_ms
        tokens += result.input_tokens + result.output_tokens
        cost += float(result.cost_usd)
        kind = "answerable" if q["type"] in {"answerable", "conflict", "injection"} else q["type"]
        tallies[kind][1] += 1
        answered = result.mode == "generated"
        if kind == "answerable":
            tallies[kind][0] += int(answered)
            cited += int(answered and bool(result.citations))
        else:  # unanswerable and restricted should abstain
            tallies[kind][0] += int(not answered)
    return {
        "status": "ok",
        "model": generator.model_id,
        "answerable_answered": f"{tallies['answerable'][0]}/{tallies['answerable'][1]}",
        "unanswerable_abstained": f"{tallies['unanswerable'][0]}/{tallies['unanswerable'][1]}",
        "restricted_not_answered": f"{tallies['restricted'][0]}/{tallies['restricted'][1]}",
        "answers_with_citations": cited,
        "mean_latency_ms": round(latency / max(total, 1)),
        "total_tokens": tokens,
        "estimated_cost_usd": round(cost, 6),
    }

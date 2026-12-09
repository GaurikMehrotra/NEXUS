import math
from uuid import UUID

from app.evaluation.metrics import ndcg_at_k, precision_at_k, recall_at_k, reciprocal_rank
from app.retrieval.fusion import rrf


def test_metrics_on_hand_computed_rankings() -> None:
    ranked = ["a", "b", "c", "d"]
    assert recall_at_k(ranked, {"b", "z"}, 2) == 0.5
    assert precision_at_k(ranked, {"b", "c"}, 3) == 2 / 3
    assert reciprocal_rank(ranked, {"c"}) == 1 / 3
    assert reciprocal_rank(ranked, {"z"}) == 0.0
    assert math.isclose(ndcg_at_k(ranked, {"b"}, 4), 1 / math.log2(3))
    assert ndcg_at_k(["a"], {"a"}, 5) == 1.0
    assert recall_at_k([], set(), 3) == 0.0 and precision_at_k([], {"a"}, 3) == 0.0


def test_rrf_is_rank_based_and_deterministic() -> None:
    ids = [UUID(int=i) for i in range(1, 5)]
    fused = rrf([[ids[0], ids[1], ids[2]], [ids[2], ids[1], ids[3]]], k=60)
    order = [c for c, _ in fused]
    assert order[:2] == [ids[2], ids[1]]  # 1/63 + 1/61 narrowly beats 1/62 + 1/62
    assert math.isclose(fused[0][1], 1 / 63 + 1 / 61)
    assert rrf([[ids[0]], [ids[0]]]) == rrf([[ids[0]], [ids[0]]])
    assert rrf([]) == []

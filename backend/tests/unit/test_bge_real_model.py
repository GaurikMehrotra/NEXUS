"""Real ``BAAI/bge-small-en-v1.5`` inference (ONNX, CPU) from the pinned, verified cache.

Runs when ``NEXUS_TEST_MODEL_CACHE`` points at a prepared cache
(``python -m app.ingestion.model_files prepare --cache-dir DIR``). CI prepares it and sets
``NEXUS_TEST_REQUIRE_MODEL=1`` so that a missing cache fails instead of skipping.
"""

from __future__ import annotations

import math
import os

import pytest

from app.ingestion.embedding import Embedder, LocalBgeEmbedder, build_embedder
from app.ingestion.model_files import BGE_SMALL, ModelFilesError, verify
from tests.conftest import make_settings

CACHE = os.environ.get("NEXUS_TEST_MODEL_CACHE", "")


def _available() -> bool:
    if not CACHE:
        return False
    try:
        verify(BGE_SMALL, CACHE)
    except ModelFilesError:
        return False
    return True


if not _available():
    if os.environ.get("NEXUS_TEST_REQUIRE_MODEL") == "1":
        raise RuntimeError("NEXUS_TEST_REQUIRE_MODEL=1 but no verified model cache was found")
    pytest.skip("BGE model cache not prepared (NEXUS_TEST_MODEL_CACHE)", allow_module_level=True)

pytestmark = pytest.mark.real_model


@pytest.fixture(scope="module")
def bge() -> Embedder:
    embedder = build_embedder(
        make_settings(embedding_provider="local", embedding_cache_dir=CACHE, embedding_threads=2)
    )
    assert isinstance(embedder, LocalBgeEmbedder)
    return embedder


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def norm(v: list[float]) -> float:
    return math.sqrt(sum(x * x for x in v))


async def test_real_vectors_have_384_normalized_dimensions(bge: Embedder) -> None:
    [doc] = await bge.embed_documents(["Employees accrue two vacation days per month."])
    query = await bge.embed_query("how many vacation days do I get")
    assert len(doc) == len(query) == 384
    assert abs(norm(doc) - 1) < 1e-3 and abs(norm(query) - 1) < 1e-3


async def test_inference_is_deterministic(bge: Embedder) -> None:
    text = "Expense reports are due within thirty days of travel."
    [a] = await bge.embed_documents([text])
    [b] = await bge.embed_documents([text])
    assert max(abs(x - y) for x, y in zip(a, b, strict=True)) < 1e-6


async def test_batching_does_not_change_vectors(bge: Embedder) -> None:
    texts = [f"Policy clause {i}: approvals require a manager." for i in range(40)]
    together = await bge.embed_documents(texts)
    alone = [(await bge.embed_documents([t]))[0] for t in texts[:3]]
    for x, y in zip(together[:3], alone, strict=True):
        assert cosine(x, y) > 0.9999


async def test_the_query_instruction_is_applied(bge: Embedder) -> None:
    text = "password rotation policy"
    [as_document] = await bge.embed_documents([text])
    as_query = await bge.embed_query(text)
    assert cosine(as_document, as_query) < 0.9999  # different input, different vector


@pytest.mark.parametrize(
    ("query", "relevant", "irrelevant"),
    [
        (
            "how many vacation days do I get",
            "Employees accrue two days of paid annual leave per month of service.",
            "VPN access requires multi-factor authentication on every login.",
        ),
        (
            "who approves travel spending",
            "Business trips must be approved by a department head before booking.",
            "The cafeteria serves breakfast between seven and nine.",
        ),
        (
            "what to do after a phishing email",
            "Report suspicious messages to the security team and do not click links.",
            "Parental leave may be split into two blocks within the first year.",
        ),
    ],
)
async def test_semantic_neighbours_rank_above_unrelated_text(
    bge: Embedder, query: str, relevant: str, irrelevant: str
) -> None:
    q = await bge.embed_query(query)
    rel, irr = await bge.embed_documents([relevant, irrelevant])
    assert cosine(q, rel) > cosine(q, irr)


async def test_a_long_chunk_is_truncated_not_rejected(bge: Embedder) -> None:
    long = "The retention schedule covers contracts, invoices and payroll records. " * 200
    [vector] = await bge.embed_documents([long])
    assert len(vector) == 384 and abs(norm(vector) - 1) < 1e-3


async def test_inputs_over_512_tokens_are_counted(bge: Embedder) -> None:
    assert isinstance(bge, LocalBgeEmbedder)
    short = "Leave accrues monthly."
    dense = "Section 4.2(b): invoices, timesheets & receipts due in 30 days (2026-03-31). " * 40
    assert bge.count_truncated([short, dense, short]) == 1

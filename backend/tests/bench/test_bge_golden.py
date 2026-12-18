"""Golden set v2 with real BGE Small: keyword vs dense vs hybrid (no reranker).

Not part of the normal run (bench). Needs the compose services and a prepared model cache:

    NEXUS_TEST_MODEL_CACHE=DIR EVAL_RESULTS_PATH=out.json \\
        uv run pytest tests/bench/test_bge_golden.py -m bench -s

The ground truth is used exactly as committed (evaluation/golden-v2.json); nothing here
tunes against it. Metrics are document-level, as computed by app.evaluation.runner.
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import AsyncIterator
from typing import Any

import anyio
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.evaluation.runner import GOLDEN_DIR, load_dataset
from app.ingestion.embedding import LocalBgeEmbedder
from app.ingestion.vectors import ChunkVectors
from tests.conftest import make_settings
from tests.integration.docs_harness import collection, upload
from tests.integration.harness import World
from tests.integration.ingest_harness import Pipeline, make_pipeline

pytestmark = [pytest.mark.integration, pytest.mark.bench]

CACHE = os.environ.get("NEXUS_TEST_MODEL_CACHE", "")


@pytest.fixture
async def bge_pipeline(world: World, superuser_engine: AsyncEngine) -> AsyncIterator[Pipeline]:
    if not CACHE:
        pytest.skip("NEXUS_TEST_MODEL_CACHE is not set")
    embedder = LocalBgeEmbedder(
        make_settings(embedding_provider="local", embedding_cache_dir=CACHE)
    )
    async for pipeline in make_pipeline(world, superuser_engine, embedder=embedder):  # type: ignore[arg-type]
        yield pipeline


async def test_golden_v2_keyword_dense_hybrid(
    world: World, bge_pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.environ.get("BGE_DIAGNOSTIC_NO_QUERY_INSTRUCTION") == "1":
        # Diagnostic only (documents are embedded identically either way): shows what the
        # documented BGE query instruction contributes. Never the production setting.
        import app.ingestion.embedding as embedding

        monkeypatch.setattr(embedding, "BGE_QUERY_INSTRUCTION", "")
    owner = await world.actor("bge-owner")
    org_id = await owner.create_org()
    col = (await collection(owner, org_id))["id"]
    data = load_dataset("acme-golden-v2")
    restricted = set(data["restricted_documents"])
    for folder in ("acme", "acme-extra"):
        for path in sorted((GOLDEN_DIR / folder).glob("*.md")):
            response = await upload(
                owner,
                org_id,
                col,
                filename=path.name,
                data=path.read_bytes(),
                title=path.stem,
                classification="restricted" if path.stem in restricted else "internal",
            )
            assert response.status_code == 201, response.text
    await bge_pipeline.drain(200)

    embedder = bge_pipeline.embedder
    assert embedder is not None
    resources = world.app.state.resources
    world.app.state.resources = dataclasses.replace(
        resources,
        embedder=embedder,
        chunk_vectors=ChunkVectors(
            resources.vector_store.client, bge_pipeline.prefix, embedder.identity
        ),
    )
    try:
        status = await owner.get(f"/api/v1/orgs/{org_id}/embeddings/status")
        assert status.json()["ready"] is True, status.text
        admin = await world.actor("bge-admin")
        await admin.join(owner, org_id, "admin")  # the persona: may not read restricted docs
        results: dict[str, Any] = {"embedding": embedder.identity.key}
        for k in (5, 10):
            run = await admin.post(
                f"/api/v1/orgs/{org_id}/evaluations/runs",
                json={"dataset": "acme-golden-v2", "k": k},
            )
            assert run.status_code == 201, run.text
            results[f"k={k}"] = run.json()["results"]
    finally:
        world.app.state.resources = resources

    for k in (5, 10):
        strategies = results[f"k={k}"]["strategies"]
        for name in ("bm25", "dense", "hybrid"):
            assert strategies[name]["status"] == "ok", strategies[name]
            assert strategies[name]["restricted_leaks"] == 0
        assert strategies["hybrid_rerank"]["status"] == "unavailable"

    if out := os.environ.get("EVAL_RESULTS_PATH"):
        await anyio.Path(out).write_text(json.dumps(results, indent=1))
    for k in (5, 10):
        print(f"\n## k={k}")
        for name in ("bm25", "dense", "hybrid"):
            s = results[f"k={k}"]["strategies"][name]
            print(
                name,
                {m: s[m] for m in s if m.startswith(("recall", "precision", "ndcg", "mrr"))},
                "leaks",
                s["restricted_leaks"],
                "unanswerable_with_results",
                s["unanswerable_with_results"],
            )

"""Model identity, model-specific collections, staged re-embedding and degraded retrieval
(ADR-011), on the real PostgreSQL and Qdrant with deterministic test embedders.

The embedders here are hash-based test doubles, so these tests verify the *plumbing*
(identity, isolation, migration, fallback, authorization), not retrieval quality.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from qdrant_client import models
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ingestion.embedding import EmbeddingIdentity
from app.ingestion.vectors import METADATA_KEY, ChunkVectors, VectorIdentityError
from app.jobs.runtime import build_worker
from tests.conftest import TEST_WORKER_DB, make_settings
from tests.integration.docs_harness import collection, upload
from tests.integration.harness import Actor, World, as_superuser
from tests.integration.ingest_harness import FakeEmbedder, Pipeline, make_pipeline

pytestmark = pytest.mark.integration


class Setup:
    """One org with documents indexed by model A; helpers to switch the API and a second
    worker to model B over the same collection prefix."""

    def __init__(self, world: World, pipeline: Pipeline, owner: Actor, org_id: uuid.UUID) -> None:
        self.world, self.pipeline, self.owner, self.org_id = world, pipeline, owner, org_id
        self.qdrant = pipeline.qdrant
        self.col = ""

    def vectors_for(self, embedder: FakeEmbedder) -> ChunkVectors:
        return ChunkVectors(self.qdrant, self.pipeline.prefix, embedder.identity)

    def name_for(self, embedder: FakeEmbedder) -> str:
        name = self.vectors_for(embedder).collection
        assert name is not None
        return name

    def serve(self, embedder: FakeEmbedder | None) -> None:
        resources = self.world.app.state.resources
        self.world.app.state.resources = dataclasses.replace(
            resources,
            embedder=embedder,
            chunk_vectors=self.vectors_for(embedder) if embedder else None,
        )

    async def doc(self, title: str, body: str, classification: str = "internal") -> dict[str, Any]:
        response = await upload(
            self.owner,
            self.org_id,
            self.col,
            filename=f"{title}.md",
            data=f"# {title}\n\n{body}\n".encode(),
            title=title,
            classification=classification,
        )
        assert response.status_code == 201, response.text
        await self.pipeline.drain()
        result: dict[str, Any] = response.json()
        return result

    async def search(self, who: Actor, query: str, strategy: str) -> dict[str, Any]:
        response = await who.post(
            f"/api/v1/orgs/{self.org_id}/search", json={"query": query, "strategy": strategy}
        )
        assert response.status_code == 200, response.text
        out: dict[str, Any] = response.json()
        return out

    async def status(self) -> dict[str, Any]:
        response = await self.owner.get(f"/api/v1/orgs/{self.org_id}/embeddings/status")
        assert response.status_code == 200, response.text
        out: dict[str, Any] = response.json()
        return out

    async def reindex(self, limit: int = 500) -> dict[str, Any]:
        response = await self.owner.post(
            f"/api/v1/orgs/{self.org_id}/embeddings/reindex", json={"limit": limit}
        )
        assert response.status_code == 202, response.text
        out: dict[str, Any] = response.json()
        return out


@pytest.fixture
async def setup(world: World, superuser_engine: AsyncEngine) -> AsyncIterator[Setup]:
    original = world.app.state.resources
    async for pipeline in make_pipeline(world, superuser_engine, embedder=FakeEmbedder()):
        owner = await world.actor("emb-owner")
        org_id = await owner.create_org()
        s = Setup(world, pipeline, owner, org_id)
        s.col = (await collection(owner, org_id))["id"]
        assert pipeline.embedder is not None
        s.serve(pipeline.embedder)
        try:
            yield s
        finally:
            world.app.state.resources = original


async def worker_for(setup: Setup, embedder: FakeEmbedder) -> Any:
    """A second worker that embeds with ``embedder`` into the same collection family."""
    config = make_settings(
        worker_database_url=TEST_WORKER_DB,
        qdrant_collection=setup.pipeline.prefix,
        job_retry_base_seconds=0,
        job_retry_max_seconds=0,
        worker_lease_seconds=30,
    )
    resources = setup.world.app.state.resources
    return build_worker(
        config,
        storage=resources.storage,
        vector_store=resources.vector_store,
        embedder=embedder,
        use_configured_embedder=False,
    )


async def records(engine: AsyncEngine, version_id: str) -> list[Any]:
    return await as_superuser(
        engine,
        "SELECT embedding_key, chunk_count, provider, model, model_revision, dimensions "
        "FROM nexus.version_embeddings WHERE version_id = :v ORDER BY embedding_key",
        v=version_id,
    )


async def points_in(setup: Setup, name: str, version_id: str) -> int:
    if not await setup.qdrant.collection_exists(name):
        return 0
    flt = models.Filter(
        must=[models.FieldCondition(key="version_id", match=models.MatchValue(value=version_id))]
    )
    return (await setup.qdrant.count(name, count_filter=flt, exact=True)).count


# --- identity and collections -----------------------------------------------------------------


async def test_ingestion_records_the_model_identity_with_the_version(
    setup: Setup, superuser_engine: AsyncEngine
) -> None:
    doc = await setup.doc("Leave", "Employees accrue leave every month.")
    version_id = doc["latest_version"]["id"]
    embedder = setup.pipeline.embedder
    assert embedder is not None
    [row] = await records(superuser_engine, version_id)
    assert row.embedding_key == embedder.identity.key
    assert (row.provider, row.model, row.model_revision, row.dimensions) == (
        "test",
        "test-hash-embedder-v1",
        "fixed",
        16,
    )
    assert row.chunk_count >= 1
    assert await points_in(setup, setup.pipeline.collection, version_id) == row.chunk_count


async def test_the_collection_is_model_specific_and_carries_its_identity(setup: Setup) -> None:
    await setup.doc("Leave", "Employees accrue leave every month.")
    embedder = setup.pipeline.embedder
    assert embedder is not None
    name = setup.pipeline.collection
    assert name == f"{setup.pipeline.prefix}_test_hash_embedder_v1_16"
    info = await setup.qdrant.get_collection(name)
    params = info.config.params.vectors
    assert isinstance(params, models.VectorParams)
    assert params.size == 16 and params.distance == models.Distance.COSINE
    assert (info.config.metadata or {})[METADATA_KEY]["key"] == embedder.identity.key
    assert {"org_id", "document_id", "version_id"} <= set(info.payload_schema)


async def test_a_collection_built_for_another_model_is_refused(setup: Setup) -> None:
    await setup.doc("Leave", "Employees accrue leave every month.")
    # Same collection name (same model name and size), different identity (revision).
    impostor = EmbeddingIdentity("test", "test-hash-embedder-v1", "other-revision", 16)
    vectors = ChunkVectors(setup.qdrant, setup.pipeline.prefix, impostor)
    assert vectors.collection == setup.pipeline.collection
    with pytest.raises(VectorIdentityError, match="was built for test:test-hash-embedder-v1@fixed"):
        await vectors.validate()
    with pytest.raises(VectorIdentityError):
        await vectors.ensure_collection()


async def test_a_collection_without_identity_metadata_is_refused(setup: Setup) -> None:
    embedder = FakeEmbedder("legacy-model")
    vectors = setup.vectors_for(embedder)
    await setup.qdrant.create_collection(
        setup.name_for(embedder),
        vectors_config=models.VectorParams(size=16, distance=models.Distance.COSINE),
    )
    with pytest.raises(VectorIdentityError):
        await vectors.validate()


async def test_vectors_of_the_wrong_size_are_never_written(setup: Setup) -> None:
    vectors = setup.vectors_for(FakeEmbedder())
    await vectors.ensure_collection()
    with pytest.raises(VectorIdentityError, match="384-dimension"):
        await vectors.replace_version(
            org_id=setup.org_id,
            document_id=uuid.uuid4(),
            version_id=uuid.uuid4(),
            points=[(uuid.uuid4(), [0.1] * 384)],
        )


# --- dense retrieval with the active model ------------------------------------------------------


async def test_dense_search_uses_the_query_path_of_the_active_model(setup: Setup) -> None:
    await setup.doc("Leave", "Employees accrue leave every month. Unused leave carries over.")
    embedder = setup.pipeline.embedder
    assert embedder is not None
    before = embedder.query_calls
    out = await setup.search(setup.owner, "leave carries over", "dense")
    assert embedder.query_calls == before + 1
    assert out["strategy"] == out["requested_strategy"] == "dense"
    assert out["degraded"] is None
    assert out["stats"]["dense"]["model"] == embedder.identity.key
    assert [p["document_title"] for p in out["passages"]][:1] == ["Leave"]


async def test_hybrid_combines_keyword_and_dense(setup: Setup) -> None:
    await setup.doc("Leave", "Employees accrue leave every month.")
    out = await setup.search(setup.owner, "leave", "hybrid")
    assert out["strategy"] == "hybrid" and out["degraded"] is None
    assert {"bm25", "dense"} <= set(out["stats"])


async def test_reranking_stays_unavailable(setup: Setup) -> None:
    await setup.doc("Leave", "Employees accrue leave every month.")
    response = await setup.owner.post(
        f"/api/v1/orgs/{setup.org_id}/search",
        json={"query": "leave", "strategy": "hybrid_rerank"},
    )
    assert response.status_code == 409
    assert "reranker" in response.text


# --- degraded modes -------------------------------------------------------------------------------


@pytest.mark.parametrize("strategy", ["dense", "hybrid"])
async def test_an_embedding_outage_falls_back_to_keyword_and_says_so(
    setup: Setup, strategy: str
) -> None:
    await setup.doc("Leave", "Employees accrue leave every month.")
    embedder = setup.pipeline.embedder
    assert embedder is not None
    embedder.fail_queries = True
    out = await setup.search(setup.owner, "leave", strategy)
    assert out["strategy"] == "bm25" and out["requested_strategy"] == strategy
    assert out["degraded"]["reason"] == "embedding_unavailable"
    assert out["degraded"]["model"] == embedder.identity.key
    assert "dense" not in out["stats"]
    assert [p["document_title"] for p in out["passages"]] == ["Leave"]


async def test_an_incomplete_index_is_not_used_for_dense_retrieval(
    setup: Setup, superuser_engine: AsyncEngine
) -> None:
    await setup.doc("Leave", "Employees accrue leave every month.")
    other = await setup.doc("Travel", "Travel needs receipts.")
    await as_superuser(
        superuser_engine,
        "DELETE FROM nexus.version_embeddings WHERE version_id = :v",
        v=other["latest_version"]["id"],
    )
    embedder = setup.pipeline.embedder
    assert embedder is not None
    before = embedder.query_calls
    out = await setup.search(setup.owner, "leave", "hybrid")
    assert out["strategy"] == "bm25"
    assert out["degraded"]["reason"] == "index_incomplete"
    assert out["degraded"]["versions_without_vectors"] == 1
    assert embedder.query_calls == before  # the model was not even asked


async def test_fallback_never_returns_documents_the_caller_cannot_read(setup: Setup) -> None:
    await setup.doc("Open", "vacation days accrue monthly for staff")
    await setup.doc("Secret", "vacation days for executives only", classification="restricted")
    member = await setup.world.actor("emb-member")
    await member.join(setup.owner, setup.org_id, "member")
    embedder = setup.pipeline.embedder
    assert embedder is not None
    for failing in (False, True):
        embedder.fail_queries = failing
        for strategy in ("dense", "hybrid", "bm25"):
            out = await setup.search(member, "vacation days executives", strategy)
            assert "Secret" not in [p["document_title"] for p in out["passages"]]


async def test_discover_reports_the_strategy_that_ran(setup: Setup) -> None:
    await setup.doc("Leave", "Employees accrue leave every month.")
    embedder = setup.pipeline.embedder
    assert embedder is not None
    embedder.fail_queries = True
    response = await setup.owner.get(f"/api/v1/orgs/{setup.org_id}/discover", params={"q": "leave"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["semantic"] is False and body["strategy"] == "bm25"
    assert body["degraded"]["reason"] == "embedding_unavailable"


# --- staged migration to another model -------------------------------------------------------------


async def test_switching_models_reembeds_into_a_new_collection_and_keeps_the_old_one(
    setup: Setup, superuser_engine: AsyncEngine
) -> None:
    a = setup.pipeline.embedder
    assert a is not None
    docs = [
        await setup.doc("Leave", "Employees accrue leave every month."),
        await setup.doc("Travel", "Travel expenses need receipts."),
    ]
    versions = [d["latest_version"]["id"] for d in docs]
    old_collection = setup.pipeline.collection

    b = FakeEmbedder("test-hash-embedder-v2")
    runtime = await worker_for(setup, b)
    try:
        setup.serve(b)  # the API now runs model B
        status = await setup.status()
        assert status["configured"]["key"] == b.identity.key
        assert status["ready"] is False and status["embedded_versions"] == 0
        assert status["searchable_versions"] == 2
        assert status["other_indexes"] == [{"embedding_key": a.identity.key, "versions": 2}]

        # Not ready: never served from model A's vectors, never half-indexed B.
        out = await setup.search(setup.owner, "leave", "hybrid")
        assert out["degraded"]["reason"] == "index_incomplete"
        assert out["degraded"]["versions_without_vectors"] == 2

        # Bounded batches; versions with a pending job are not queued twice.
        assert await setup.reindex(limit=1) == {"queued": 1, "already_pending": 0, "remaining": 1}
        assert await setup.reindex(limit=1) == {"queued": 1, "already_pending": 1, "remaining": 0}
        assert await setup.reindex() == {"queued": 0, "already_pending": 2, "remaining": 0}
        assert (await setup.status())["pending_jobs"] == 2

        assert await runtime.worker.drain(10) == 2
        status = await setup.status()
        assert status["ready"] is True and status["embedded_versions"] == 2
        assert status["pending_jobs"] == 0

        new_collection = setup.name_for(b)
        assert new_collection != old_collection
        for version_id in versions:
            keys = [r.embedding_key for r in await records(superuser_engine, version_id)]
            assert keys == sorted([a.identity.key, b.identity.key])
            # The old index is untouched: still there, still complete.
            assert await points_in(setup, old_collection, version_id) >= 1
            assert await points_in(setup, new_collection, version_id) == await points_in(
                setup, old_collection, version_id
            )

        before = b.query_calls
        out = await setup.search(setup.owner, "leave", "dense")
        assert out["degraded"] is None and b.query_calls == before + 1
        assert out["stats"]["dense"]["model"] == b.identity.key

        # Nothing left to do: a further request queues nothing.
        assert await setup.reindex() == {"queued": 0, "already_pending": 0, "remaining": 0}
    finally:
        await runtime.close()


async def test_an_interrupted_reembed_is_retried_without_duplicates(
    setup: Setup, superuser_engine: AsyncEngine
) -> None:
    doc = await setup.doc("Leave", "Employees accrue leave every month. " * 40)
    version_id = doc["latest_version"]["id"]
    b = FakeEmbedder("test-hash-embedder-v2")
    b.fail_times = 1  # the first attempt dies mid-way
    runtime = await worker_for(setup, b)
    try:
        setup.serve(b)
        await setup.reindex()
        assert await runtime.worker.run_once()
        job = (
            await as_superuser(
                superuser_engine,
                "SELECT status, last_error FROM nexus.jobs WHERE kind = 'embed_version' "
                "AND payload->>'version_id' = :v",
                v=version_id,
            )
        )[0]
        assert job.status == "queued" and job.last_error == "embedding_failed"
        assert len(await records(superuser_engine, version_id)) == 1  # only model A's
        assert (await setup.status())["ready"] is False

        await runtime.worker.drain(5)
        assert (await setup.status())["ready"] is True
        [chunks] = await as_superuser(
            superuser_engine,
            "SELECT count(*) AS n FROM nexus.chunks WHERE version_id = :v",
            v=version_id,
        )
        assert await points_in(setup, setup.name_for(b), version_id) == chunks.n

        # Running the same work again overwrites rather than duplicates.
        await as_superuser(
            superuser_engine,
            "DELETE FROM nexus.version_embeddings WHERE version_id = :v AND embedding_key = :k",
            v=version_id,
            k=b.identity.key,
        )
        await setup.reindex()
        await runtime.worker.drain(5)
        assert await points_in(setup, setup.name_for(b), version_id) == chunks.n
    finally:
        await runtime.close()


async def test_a_job_queued_for_another_model_is_refused(
    setup: Setup, superuser_engine: AsyncEngine
) -> None:
    doc = await setup.doc("Leave", "Employees accrue leave every month.")
    b = FakeEmbedder("test-hash-embedder-v2")
    runtime = await worker_for(setup, b)
    try:
        setup.serve(b)
        await setup.reindex()  # queued for B
        c = FakeEmbedder("test-hash-embedder-v3")
        other = await worker_for(setup, c)  # ...but a worker running model C picks it up
        try:
            assert await other.worker.run_once()
        finally:
            await other.close()
        job = (
            await as_superuser(
                superuser_engine,
                "SELECT status, last_error FROM nexus.jobs WHERE kind = 'embed_version' "
                "AND payload->>'version_id' = :v",
                v=doc["latest_version"]["id"],
            )
        )[0]
        assert job.status == "dead" and job.last_error.startswith("embedding_model_changed")
        assert not await setup.qdrant.collection_exists(setup.name_for(c))
    finally:
        await runtime.close()


async def test_chunks_rewritten_during_embedding_are_never_recorded_as_embedded(
    setup: Setup, superuser_engine: AsyncEngine
) -> None:
    doc = await setup.doc("Leave", "Employees accrue leave every month.")
    version_id = doc["latest_version"]["id"]
    b = FakeEmbedder("test-hash-embedder-v2")
    original = b.embed_documents
    rewrites = 1

    async def reprocessed_meanwhile(texts: Sequence[str]) -> list[list[float]]:
        nonlocal rewrites
        if rewrites:
            rewrites -= 1
            await as_superuser(
                superuser_engine,
                "UPDATE nexus.chunks SET content_hash = sha256(content_hash) WHERE version_id = :v",
                v=version_id,
            )
        return await original(texts)

    b.embed_documents = reprocessed_meanwhile  # type: ignore[method-assign]
    runtime = await worker_for(setup, b)
    try:
        setup.serve(b)
        await setup.reindex()
        assert await runtime.worker.run_once()
        keys = [r.embedding_key for r in await records(superuser_engine, version_id)]
        assert b.identity.key not in keys
        out = await setup.search(setup.owner, "leave", "hybrid")
        assert out["degraded"]["reason"] == "index_incomplete"
        await runtime.worker.drain(5)  # the retry embeds the current chunks
        keys = [r.embedding_key for r in await records(superuser_engine, version_id)]
        assert b.identity.key in keys
    finally:
        await runtime.close()


# --- deletion and version replacement ---------------------------------------------------------------


async def test_reprocessing_drops_every_model_record_and_vector_of_the_version(
    setup: Setup, superuser_engine: AsyncEngine
) -> None:
    doc = await setup.doc("Leave", "Employees accrue leave every month.")
    version_id = doc["latest_version"]["id"]
    b = FakeEmbedder("test-hash-embedder-v2")
    runtime = await worker_for(setup, b)
    try:
        setup.serve(b)
        await setup.reindex()
        await runtime.worker.drain(5)
        assert len(await records(superuser_engine, version_id)) == 2
    finally:
        await runtime.close()
    # Model A's worker reprocesses the version: B's vectors are now stale and must go.
    setup.serve(setup.pipeline.embedder)
    response = await setup.owner.post(
        f"/api/v1/orgs/{setup.org_id}/documents/{doc['id']}/versions/{version_id}/reprocess"
    )
    assert response.status_code == 202, response.text
    await setup.pipeline.drain()
    assert [r.embedding_key for r in await records(superuser_engine, version_id)] == [
        setup.pipeline.embedder.identity.key  # type: ignore[union-attr]
    ]
    assert await points_in(setup, setup.name_for(b), version_id) == 0
    assert await points_in(setup, setup.pipeline.collection, version_id) >= 1


async def test_deleting_a_document_purges_it_from_every_model_collection(
    setup: Setup, superuser_engine: AsyncEngine
) -> None:
    doc = await setup.doc("Leave", "Employees accrue leave every month.")
    version_id = doc["latest_version"]["id"]
    b = FakeEmbedder("test-hash-embedder-v2")
    runtime = await worker_for(setup, b)
    try:
        setup.serve(b)
        await setup.reindex()
        await runtime.worker.drain(5)
    finally:
        await runtime.close()
    response = await setup.owner.delete(f"/api/v1/orgs/{setup.org_id}/documents/{doc['id']}")
    assert response.status_code == 202, response.text
    await setup.pipeline.drain()
    for name in (setup.pipeline.collection, setup.name_for(b)):
        assert await points_in(setup, name, version_id) == 0
    assert await records(superuser_engine, version_id) == []


async def test_dense_search_is_confined_to_the_callers_org(setup: Setup, world: World) -> None:
    await setup.doc("Leave", "Employees accrue leave every month.")
    stranger = await world.actor("emb-stranger")
    other_org = await stranger.create_org()
    other_col = (await collection(stranger, other_org))["id"]
    response = await upload(
        stranger, other_org, other_col, filename="x.md", data=b"# Leave\n\nOur leave rules.\n"
    )
    assert response.status_code == 201
    await setup.pipeline.drain()
    response = await stranger.post(
        f"/api/v1/orgs/{other_org}/search", json={"query": "leave every month", "strategy": "dense"}
    )
    assert response.status_code == 200, response.text
    ids = {p["document_id"] for p in response.json()["passages"]}
    assert ids and all(i != "" for i in ids)
    own = await setup.search(setup.owner, "leave every month", "dense")
    assert ids.isdisjoint({p["document_id"] for p in own["passages"]})


# --- administration ------------------------------------------------------------------------------------


async def test_only_administrators_see_status_or_start_a_reindex(setup: Setup) -> None:
    member = await setup.world.actor("emb-plain")
    await member.join(setup.owner, setup.org_id, "member")
    assert (await member.get(f"/api/v1/orgs/{setup.org_id}/embeddings/status")).status_code == 403
    response = await member.post(f"/api/v1/orgs/{setup.org_id}/embeddings/reindex", json={})
    assert response.status_code == 403


async def test_reindex_without_a_model_is_refused(setup: Setup) -> None:
    setup.serve(None)
    response = await setup.owner.post(f"/api/v1/orgs/{setup.org_id}/embeddings/reindex", json={})
    assert response.status_code == 409
    status = await setup.status()
    assert status["configured"] is None and status["ready"] is False


async def test_reindex_requests_are_audited_without_content(
    setup: Setup, superuser_engine: AsyncEngine
) -> None:
    await setup.doc("Leave", "Employees accrue leave every month.")
    b = FakeEmbedder("test-hash-embedder-v2")
    setup.serve(b)
    await setup.reindex()
    [event] = await as_superuser(
        superuser_engine,
        "SELECT metadata FROM nexus.audit_events "
        "WHERE action = 'embeddings.reindex_requested' AND org_id = :o",
        o=setup.org_id,
    )
    assert event.metadata == {"embedding_key": b.identity.key, "queued": 1}


# --- answering with dense retrieval on -------------------------------------------------------------


async def _ask(setup: Setup, question: str) -> dict[str, Any]:
    conv = await setup.owner.post(f"/api/v1/orgs/{setup.org_id}/conversations", json={})
    assert conv.status_code == 201, conv.text
    response = await setup.owner.post(
        f"/api/v1/orgs/{setup.org_id}/conversations/{conv.json()['id']}/messages",
        json={"question": question},
    )
    assert response.status_code in (200, 201), response.text
    out: dict[str, Any] = response.json()
    return out


async def test_dense_neighbours_alone_never_count_as_evidence(setup: Setup) -> None:
    await setup.doc("Leave", "Employees accrue leave every month. Unused leave carries over.")
    # Dense retrieval returns the nearest chunk even for nonsense; the answer must still
    # abstain exactly as it does without embeddings.
    out = await setup.search(setup.owner, "zebra unicorn quantum", "hybrid")
    assert out["passages"] and out["degraded"] is None
    msg = await _ask(setup, "zebra unicorn quantum")
    assert msg["answer_mode"] == "abstained" and msg["abstention_reason"] == "no_evidence"
    msg = await _ask(setup, "how does leave accrue")
    assert msg["answer_mode"] == "evidence_only"

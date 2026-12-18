"""Retrieval engine: BM25 exactness, authorization, revocation, fusion, traces (Phase 5)."""

from __future__ import annotations

import dataclasses
import math
import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ingestion.analyzer import analyze
from app.ingestion.vectors import ChunkVectors
from app.retrieval.bm25 import bm25_search
from tests.integration.docs_harness import collection, grant, upload
from tests.integration.harness import Actor, World, as_superuser
from tests.integration.ingest_harness import Pipeline

pytestmark = pytest.mark.integration

ACME = {
    "leave": "Employees accrue leave every month. Unused leave days carry over to next year.",
    "travel": "Travel expenses need receipts. Flights are booked through the travel desk.",
    "security": "Passwords must be rotated. Security incidents are reported to the security team.",
    "parental": "Parental leave is sixteen weeks. Parental leave can be split into two blocks.",
}


def md(title: str, body: str) -> bytes:
    return f"# {title}\n\n{body}\n".encode()


class Org:
    def __init__(self, world: World, owner: Actor, org_id: uuid.UUID, col: str) -> None:
        self.world, self.owner, self.org_id, self.col = world, owner, org_id, col

    async def doc(
        self,
        pipeline: Pipeline,
        title: str,
        body: str,
        *,
        classification: str = "internal",
        tags: str = "",
        collection_id: str | None = None,
    ) -> dict[str, Any]:
        response = await upload(
            self.owner,
            self.org_id,
            collection_id or self.col,
            filename=f"{title}.md",
            data=md(title, body),
            title=title,
            classification=classification,
            tags=tags,
        )
        assert response.status_code == 201, response.text
        await pipeline.drain()
        doc: dict[str, Any] = response.json()
        return doc

    async def search(self, who: Actor, query: str, **body: Any) -> Any:
        return await who.post(f"/api/v1/orgs/{self.org_id}/search", json={"query": query, **body})

    async def member(self, name: str = "reader", role: str = "member") -> Actor:
        actor = await self.world.actor(name)
        await actor.join(self.owner, self.org_id, role)
        return actor


@pytest.fixture
async def org(world: World, keyword_only: Pipeline) -> tuple[Org, Pipeline]:
    owner = await world.actor("ret-owner")
    org_id = await owner.create_org()
    col = await collection(owner, org_id)
    return Org(world, owner, org_id, col["id"]), keyword_only


def titles(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [p["document_title"] for p in response.json()["passages"]]


# --- BM25 exactness -------------------------------------------------------------------


async def reference_scores(
    engine: AsyncEngine, org_id: uuid.UUID, version_ids: list[str], query: str
) -> dict[str, float]:
    chunks = await as_superuser(
        engine,
        "SELECT id, token_count FROM nexus.chunks WHERE org_id = :o AND version_id = ANY(CAST(:v AS uuid[]))",
        o=org_id,
        v=version_ids,
    )
    postings = await as_superuser(
        engine,
        "SELECT chunk_id, term, tf FROM nexus.chunk_terms WHERE org_id = :o AND version_id = ANY(CAST(:v AS uuid[]))",
        o=org_id,
        v=version_ids,
    )
    tf: dict[Any, dict[str, int]] = {}
    for p in postings:
        tf.setdefault(p.chunk_id, {})[p.term] = p.tf
    n = len(chunks)
    avgdl = sum(c.token_count for c in chunks) / n
    terms = set(analyze(query))
    df = {t: sum(1 for c in chunks if t in tf.get(c.id, {})) for t in terms}
    scores: dict[str, float] = {}
    for c in chunks:
        total = 0.0
        for t in terms:
            f = tf.get(c.id, {}).get(t)
            if not f:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            total += idf * f * 2.2 / (f + 1.2 * (1 - 0.75 + 0.75 * c.token_count / avgdl))
        if total:
            scores[str(c.id)] = total
    return scores


async def test_bm25_matches_the_reference_implementation(
    org: tuple[Org, Pipeline], superuser_engine: AsyncEngine
) -> None:
    o, pipeline = org
    docs = [await o.doc(pipeline, k, v) for k, v in ACME.items()]
    versions = [d["latest_version"]["id"] for d in docs]
    sessions = o.world.app.state.resources.sessions
    from app.db.session import scoped_transaction

    for query in (
        "leave",
        "parental leave policy",
        "security team incidents",
        "leave leave travel",
        "the of",
    ):
        async with scoped_transaction(
            sessions, user_id=o.owner.user_id, org_id=o.org_id
        ) as session:
            result = await bm25_search(
                session, org_id=o.org_id, user_id=o.owner.user_id, query=query, limit=100
            )
        expected = (
            await reference_scores(superuser_engine, o.org_id, versions, query)
            if analyze(query)
            else {}
        )
        got = {str(h.chunk_id): h.score for h in result.hits}
        assert got.keys() == expected.keys(), query
        for key, score in got.items():
            assert abs(score - expected[key]) < 1e-9, (query, key)
        ranked = [h.score for h in result.hits]
        assert ranked == sorted(ranked, reverse=True)


async def test_unreadable_documents_do_not_change_a_members_scores(
    org: tuple[Org, Pipeline],
) -> None:
    """T-08: corpus statistics are computed over the caller's authorized set only."""
    o, pipeline = org
    member = await o.member()
    for k, v in ACME.items():
        await o.doc(pipeline, k, v)
    before = (await o.search(member, "leave policy")).json()["passages"]
    assert before
    await o.doc(
        pipeline,
        "secret",
        "leave policy leave policy leave policy " * 5,
        classification="restricted",
    )
    after = (await o.search(member, "leave policy")).json()["passages"]
    assert [(p["chunk_id"], p["score"]) for p in before] == [
        (p["chunk_id"], p["score"]) for p in after
    ]
    assert "secret" not in [p["document_title"] for p in after]
    # An administrator who does not own the document is not an automatic reader either.
    admin = await o.member("plain-admin", "admin")
    assert "secret" not in titles(await o.search(admin, "leave policy"))


# --- authorization and tenancy ---------------------------------------------------------


async def test_revocation_is_immediate_and_tenants_are_isolated(
    org: tuple[Org, Pipeline], world: World
) -> None:
    o, pipeline = org
    member = await o.member()
    doc = await o.doc(
        pipeline, "hr", "salary bands and compensation review", classification="confidential"
    )
    assert titles(await o.search(member, "salary compensation")) == []
    allow = await grant(o.owner, o.org_id, doc["id"], principal_id=member.user_id)
    assert allow.status_code == 201, allow.text
    assert titles(await o.search(member, "salary compensation")) == ["hr"]
    revoke = await o.owner.delete(
        f"/api/v1/orgs/{o.org_id}/documents/{doc['id']}/acl/{allow.json()['id']}"
    )
    assert revoke.status_code == 204
    assert titles(await o.search(member, "salary compensation")) == []  # the very next request

    outsider = await world.actor("ret-outsider")
    other_org = await outsider.create_org()
    assert (
        await outsider.post(f"/api/v1/orgs/{o.org_id}/search", json={"query": "salary"})
    ).status_code == 404
    assert (
        titles(await outsider.post(f"/api/v1/orgs/{other_org}/search", json={"query": "salary"}))
        == []
    )


async def test_archived_and_deleted_documents_leave_the_results(org: tuple[Org, Pipeline]) -> None:
    o, pipeline = org
    d1 = await o.doc(pipeline, "old", "legacy handbook content")
    assert titles(await o.search(o.owner, "legacy handbook")) == ["old"]
    assert (
        await o.owner.post(f"/api/v1/orgs/{o.org_id}/documents/{d1['id']}/archive")
    ).status_code == 200
    assert titles(await o.search(o.owner, "legacy handbook")) == []


async def test_new_versions_are_served_only_once_complete(org: tuple[Org, Pipeline]) -> None:
    o, pipeline = org
    d = await o.doc(pipeline, "policy", "original wording about umbrellas")
    r = await o.owner.post(
        f"/api/v1/orgs/{o.org_id}/documents/{d['id']}/versions",
        files={
            "file": (
                "policy.md",
                md("policy", "replacement wording about bicycles"),
                "text/markdown",
            )
        },
    )
    assert r.status_code == 201, r.text
    # Not processed yet: the previous version keeps serving.
    assert titles(await o.search(o.owner, "umbrellas")) == ["policy"]
    assert titles(await o.search(o.owner, "bicycles")) == []
    await pipeline.drain()
    assert titles(await o.search(o.owner, "umbrellas")) == []
    assert titles(await o.search(o.owner, "bicycles")) == ["policy"]


# --- filters, dedup, parameters ----------------------------------------------------------


async def test_filters_dedup_and_parameters(org: tuple[Org, Pipeline]) -> None:
    o, pipeline = org
    second = (await collection(o.owner, o.org_id, "Second"))["id"]
    a = await o.doc(pipeline, "a", "quarterly planning calendar", tags="plan")
    b = await o.doc(
        pipeline,
        "b",
        "quarterly planning calendar updated",
        tags="ops",
        collection_id=second,
        classification="public",
    )
    assert set(titles(await o.search(o.owner, "quarterly planning"))) == {"a", "b"}
    assert titles(await o.search(o.owner, "quarterly", filters={"tags": ["ops"]})) == ["b"]
    assert titles(await o.search(o.owner, "quarterly", filters={"collection_ids": [second]})) == [
        "b"
    ]
    assert titles(await o.search(o.owner, "quarterly", filters={"document_ids": [a["id"]]})) == [
        "a"
    ]
    assert titles(
        await o.search(o.owner, "quarterly", filters={"classifications": ["public"]})
    ) == ["b"]
    assert (
        await o.search(o.owner, "q", filters={"classifications": ["secret"]})
    ).status_code == 422
    assert b["id"]

    # Identical passages collapse to the best-ranked one.
    await o.doc(pipeline, "copy1", "identical boilerplate sentence about lanyards")
    await pipeline_dupe(o, pipeline)
    result = (await o.search(o.owner, "lanyards")).json()
    assert len(result["passages"]) == 1 and result["stats"]["deduplicated"] >= 1

    assert len((await o.search(o.owner, "quarterly", top_k=1)).json()["passages"]) == 1
    assert (await o.search(o.owner, "quarterly", top_k=0)).status_code == 422
    assert (await o.search(o.owner, "   ")).status_code == 422
    member = await o.member()
    assert (await o.search(member, "quarterly", params={"k1": 2.0})).status_code == 403
    assert (await o.search(o.owner, "quarterly", params={"k1": 9})).status_code == 422
    tuned = await o.search(o.owner, "quarterly", params={"b": 0.0, "k1": 2.0})
    assert tuned.status_code == 200


async def pipeline_dupe(o: Org, pipeline: Pipeline) -> None:
    await upload(
        o.owner,
        o.org_id,
        o.col,
        filename="copy2.md",
        data=md("copy1", "identical boilerplate sentence about lanyards"),
        title="copy2",
        allow_duplicate="true",
    )
    await pipeline.drain()


async def test_stopword_only_and_unknown_queries_return_nothing(org: tuple[Org, Pipeline]) -> None:
    o, pipeline = org
    await o.doc(pipeline, "x", "plain content")
    assert (await o.search(o.owner, "the of and")).json()["passages"] == []
    assert (await o.search(o.owner, "zzzunknownterm")).json()["passages"] == []


# --- strategies that need models are honest about it ----------------------------------------


@pytest.mark.parametrize("strategy", ["dense", "hybrid", "hybrid_rerank"])
async def test_model_strategies_are_unavailable_without_models(
    org: tuple[Org, Pipeline], strategy: str
) -> None:
    o, pipeline = org
    await o.doc(pipeline, "x", "plain content")
    response = await o.search(o.owner, "plain", strategy=strategy)
    assert response.status_code == 409 and "unavailable" in response.json()["type"]
    default = await o.search(o.owner, "plain")
    assert default.json()["strategy"] == "bm25"  # BM25 works without embeddings


# --- traces ----------------------------------------------------------------------------------


async def test_traces_hold_no_text_and_are_filtered_on_read(
    org: tuple[Org, Pipeline], superuser_engine: AsyncEngine
) -> None:
    o, pipeline = org
    member = await o.member()
    admin = await o.member("trace-admin", "admin")
    doc = await o.doc(
        pipeline, "hr", "pension contributions explained", classification="confidential"
    )
    allow = await grant(o.owner, o.org_id, doc["id"], principal_id=member.user_id)
    response = await o.search(member, "pension contributions")
    trace_id = response.json()["trace_id"]
    stats = response.json()["stats"]
    assert stats["bm25"]["terms"] == ["contribut", "pension"] and stats["bm25"]["n_docs"] >= 1

    stored = await as_superuser(
        superuser_engine,
        "SELECT params, stats, results, query_hash FROM nexus.retrieval_traces WHERE id = :i",
        i=trace_id,
    )
    blob = str(stored[0].params) + str(stored[0].stats) + str(stored[0].results)
    assert "pension" not in blob.replace(
        "'pension'", ""
    )  # no passage or query text outside term stems
    assert "explained" not in blob and len(stored[0].query_hash) == 32

    base = f"/api/v1/orgs/{o.org_id}/retrieval/traces/{trace_id}"
    seen = (await member.get(base)).json()
    assert len(seen["results"]) == 1 and seen["hidden_results"] == 0
    assert (await admin.get(base)).json()["results"] == []  # admins see only what they may read
    assert (await admin.get(base)).status_code == 200
    stranger = await o.member("trace-stranger")
    assert (await stranger.get(base)).status_code == 404
    await o.owner.delete(f"/api/v1/orgs/{o.org_id}/documents/{doc['id']}/acl/{allow.json()['id']}")
    after = (await member.get(base)).json()
    assert after["results"] == [] and after["hidden_results"] == 1


# --- hybrid plumbing with test doubles (not a claim that hybrid is operational) ----------------


class SpyReranker:
    model_id = "test-spy-reranker"

    def __init__(self) -> None:
        self.seen: list[str] = []

    async def rerank(self, query: str, passages: list[str]) -> list[float]:
        self.seen.extend(passages)
        return [float(len(passages) - i) for i in range(len(passages))]


async def test_fusion_revalidation_and_reranker_input_use_test_doubles(
    world: World, superuser_engine: AsyncEngine
) -> None:
    from tests.integration.ingest_harness import FakeEmbedder, make_pipeline

    owner = await world.actor("hyb-owner")
    org_id = await owner.create_org()
    col = (await collection(owner, org_id))["id"]
    async for pipeline in make_pipeline(world, superuser_engine, embedder=FakeEmbedder()):
        o = Org(world, owner, org_id, col)
        member = await o.member()
        await o.doc(pipeline, "open", "vacation days accrue monthly for staff")
        secret = await o.doc(
            pipeline, "hidden", "vacation days for executives only", classification="restricted"
        )
        resources = world.app.state.resources
        spy = SpyReranker()
        # Stale vectors: the retriever "finds" the restricted chunk anyway; revalidation must drop it.
        assert pipeline.embedder is not None
        vectors = ChunkVectors(
            resources.vector_store.client, pipeline.prefix, pipeline.embedder.identity
        )
        real_search = vectors.search

        async def leaky(
            vector: Any,
            *,
            _s: str = secret["latest_version"]["id"],
            _r: Any = real_search,
            **kw: Any,
        ) -> Any:
            kw["version_ids"] = [uuid.UUID(_s), *kw["version_ids"]]
            return await _r(vector, **kw)

        vectors.search = leaky  # type: ignore[method-assign]
        world.app.state.resources = dataclasses.replace(
            resources, embedder=pipeline.embedder, reranker=spy, chunk_vectors=vectors
        )
        try:
            hybrid = (await o.search(member, "vacation days", strategy="hybrid")).json()
            assert [p["document_title"] for p in hybrid["passages"]] == ["open"]
            assert set(hybrid["passages"][0]["sources"]) == {"bm25", "dense"}
            assert hybrid["stats"]["revalidation"]["dropped"] >= 1
            reranked = (await o.search(member, "vacation days", strategy="hybrid_rerank")).json()
            assert [p["document_title"] for p in reranked["passages"]] == ["open"]
            assert spy.seen and all("executives" not in text for text in spy.seen)  # AZ-14
            dense = (await o.search(member, "vacation days", strategy="dense")).json()
            assert all(p["document_title"] == "open" for p in dense["passages"])
        finally:
            world.app.state.resources = resources


async def test_candidate_revalidation_matches_the_full_authorized_set(
    org: tuple[Org, Pipeline], superuser_engine: AsyncEngine
) -> None:
    """authorized_versions_among must apply exactly the authorized_versions rule."""
    o, pipeline = org
    member = await o.member()
    await o.doc(pipeline, "open", "alpha beta gamma")
    await o.doc(pipeline, "closed", "alpha beta gamma", classification="restricted")
    granted = await o.doc(pipeline, "granted", "alpha beta gamma", classification="confidential")
    await grant(o.owner, o.org_id, granted["id"], principal_id=member.user_id)
    for who in (member, o.owner):
        full = await as_superuser(
            superuser_engine,
            "SELECT version_id FROM nexus.authorized_versions(:u, :o)",
            u=who.user_id,
            o=o.org_id,
        )
        everything = await as_superuser(
            superuser_engine,
            "SELECT id FROM nexus.document_versions WHERE org_id = :o",
            o=o.org_id,
        )
        among = await as_superuser(
            superuser_engine,
            "SELECT version_id FROM nexus.authorized_versions_among(:u, :o, CAST(:v AS uuid[]))",
            u=who.user_id,
            o=o.org_id,
            v=[r.id for r in everything],
        )
        assert {r.version_id for r in full} == {r.version_id for r in among}


async def test_trace_of_another_user_is_not_found_az18(org: tuple[Org, Pipeline]) -> None:
    o, pipeline = org
    await o.doc(pipeline, "leave", "Employees accrue leave every month.")
    alice, bob = await o.member("az18-a"), await o.member("az18-b")
    trace_id = (await o.search(alice, "leave")).json()["trace_id"]
    url = f"/api/v1/orgs/{o.org_id}/retrieval/traces/{trace_id}"
    assert (await alice.get(url)).status_code == 200
    assert (await bob.get(url)).status_code == 404

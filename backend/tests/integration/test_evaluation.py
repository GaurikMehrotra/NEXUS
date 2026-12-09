"""Golden-set evaluation over the fictional Acme corpus (Phase 5)."""

from __future__ import annotations

import pytest

from app.evaluation.runner import GOLDEN_DIR, load_dataset
from tests.integration.docs_harness import collection, grant, upload
from tests.integration.harness import World
from tests.integration.ingest_harness import Pipeline

pytestmark = pytest.mark.integration

CORPUS = GOLDEN_DIR / "acme"


def test_the_golden_set_is_well_formed() -> None:
    data = load_dataset("acme-golden-v1")
    questions = data["questions"]
    assert len(questions) >= 30
    kinds = {q["type"] for q in questions}
    assert kinds == {"answerable", "unanswerable", "restricted"}
    stems = {p.stem for p in CORPUS.glob("*.md")}
    for q in questions:
        assert set(q["relevant"]) <= stems
        assert (q["relevant"] == []) == (q["type"] == "unanswerable")
    assert set(data["restricted_documents"]) <= stems


async def test_evaluation_runs_store_metrics_and_report_unavailable_strategies(
    world: World, keyword_only: Pipeline
) -> None:
    owner = await world.actor("eval-owner")
    org_id = await owner.create_org()
    col = (await collection(owner, org_id))["id"]
    admin = await world.actor("eval-admin")
    await admin.join(owner, org_id, "admin")
    restricted = set(load_dataset("acme-golden-v1")["restricted_documents"])
    for path in sorted(CORPUS.glob("*.md")):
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
    await keyword_only.drain(100)

    member = await world.actor("eval-member")
    await member.join(owner, org_id, "member")
    assert (
        await member.post(f"/api/v1/orgs/{org_id}/evaluations/runs", json={})
    ).status_code == 403
    assert (
        await admin.post(f"/api/v1/orgs/{org_id}/evaluations/runs", json={"dataset": "nope"})
    ).status_code == 404

    created = await admin.post(f"/api/v1/orgs/{org_id}/evaluations/runs", json={"k": 5})
    assert created.status_code == 201, created.text
    run = created.json()
    strategies = run["results"]["strategies"]
    for name in ("dense", "hybrid", "hybrid_rerank"):
        assert strategies[name]["status"] == "unavailable"  # no model is configured: not simulated
    bm25 = strategies["bm25"]
    assert bm25["status"] == "ok" and bm25["answerable_questions"] == 32
    assert bm25["restricted_leaks"] == 0  # the admin is not a reader of restricted documents
    assert (
        bm25["recall@5"] >= 0.6 and 0 < bm25["mrr"] <= 1
    )  # lexical baseline; paraphrases cost recall

    listed = (await admin.get(f"/api/v1/orgs/{org_id}/evaluations/runs")).json()
    assert [r["id"] for r in listed] == [run["id"]]
    assert (
        await admin.get(f"/api/v1/orgs/{org_id}/evaluations/runs/{run['id']}")
    ).status_code == 200
    other = await world.actor("eval-other")
    other_org = await other.create_org()
    assert (
        await other.get(f"/api/v1/orgs/{other_org}/evaluations/runs/{run['id']}")
    ).status_code == 404

    # Granting the admin read access to the restricted document registers as a leak for that persona.
    docs = (
        await owner.get(f"/api/v1/orgs/{org_id}/documents", params={"q": "executive-compensation"})
    ).json()["items"]
    await grant(owner, org_id, docs[0]["id"], principal_id=admin.user_id)
    again = (await admin.post(f"/api/v1/orgs/{org_id}/evaluations/runs", json={"k": 5})).json()
    assert again["results"]["strategies"]["bm25"]["restricted_leaks"] > 0

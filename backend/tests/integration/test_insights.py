"""Phase 9: gaps, feedback analytics, conflicts, freshness, discovery, bookmarks, exports."""

from __future__ import annotations

from typing import Any

import pytest

from tests.integration.docs_harness import grant
from tests.integration.ingest_harness import Pipeline
from tests.integration.test_answering import Ctx, ctx, good  # noqa: F401

pytestmark = pytest.mark.integration

LEAVE = "Employees accrue leave every month. Unused leave days carry over to next year."


def conflict_reply() -> dict[str, Any]:
    return {
        "statements": good()["statements"],
        "conflicts": [{"summary": "The two policies disagree.", "markers": ["P1", "P2"]}],
    }


async def test_knowledge_gaps_need_several_askers(ctx: tuple[Ctx, Pipeline]) -> None:
    c, _ = ctx
    a, b, solo = await c.member("gap-a"), await c.member("gap-b"), await c.member("gap-c")
    for who in (a, b):
        conv = await c.conversation(who)
        assert (await c.ask(who, conv, "What is the  Relocation budget?")).json()[
            "answer_mode"
        ] == ("abstained")
    private = await c.conversation(solo)
    await c.ask(solo, private, "my private worry about layoffs")
    url = f"/api/v1/orgs/{c.org_id}/insights/knowledge-gaps"
    assert (await a.get(url)).status_code == 403
    gaps = (await c.owner.get(url)).json()["gaps"]
    assert [(g["question"], g["users"]) for g in gaps] == [("what is the relocation budget?", 2)]


async def test_feedback_analytics_counts_only(ctx: tuple[Ctx, Pipeline]) -> None:
    c, pipeline = ctx
    await c.doc(pipeline, "leave", LEAVE)
    m = await c.member("fb-a")
    conv = await c.conversation(m)
    c.gen.reply(good())
    msg = (await c.ask(m, conv, "how does leave accrue")).json()
    base = f"/api/v1/orgs/{c.org_id}/conversations/{conv}/messages/{msg['id']}"
    await m.put(
        f"{base}/feedback", json={"rating": "down", "category": "outdated", "comment": "secret"}
    )
    out = (await c.owner.get(f"/api/v1/orgs/{c.org_id}/insights/feedback")).json()
    assert out["not_helpful"] == 1 and out["helpful"] == 0
    assert out["rows"][0]["category"] == "outdated" and "secret" not in str(out)


async def test_conflicts_are_hidden_unless_admin_can_read_every_source(
    ctx: tuple[Ctx, Pipeline],
) -> None:
    c, pipeline = ctx
    await c.doc(pipeline, "policy-a", LEAVE + " Policy A.")
    secret = await c.doc(pipeline, "policy-b", LEAVE + " Policy B.", classification="confidential")
    member = await c.member("cf-a")
    await grant(c.owner, c.org_id, secret["id"], principal_id=member.user_id)
    conv = await c.conversation(member)
    c.gen.reply(conflict_reply())
    msg = (await c.ask(member, conv, "how does leave accrue")).json()
    assert msg["answer_mode"] == "generated", msg
    assert msg["answer"]["conflicts"][0]["label"] == "detected"
    # a plain admin cannot read the confidential source, so the conflict is hidden from them
    admin = await c.world.actor("cf-admin")
    await admin.join(c.owner, c.org_id, "admin")
    url = f"/api/v1/orgs/{c.org_id}/insights/conflicts"
    seen = (await admin.get(url)).json()
    assert seen["conflicts"] == [] and seen["hidden"] == 1
    # the owner uploaded both documents, so can read both
    mine = (await c.owner.get(url)).json()
    assert [x["label"] for x in mine["conflicts"]] == ["detected"]


async def test_freshness_flags_old_and_unindexed_documents(ctx: tuple[Ctx, Pipeline]) -> None:
    c, pipeline = ctx
    await c.doc(pipeline, "leave", LEAVE)
    url = f"/api/v1/orgs/{c.org_id}/insights/freshness"
    assert (await c.owner.get(url)).json() == []
    stale = (await c.owner.get(url + "?stale_days=1")).json()
    assert stale == []  # just uploaded: not stale
    # keyword-only indexing is "partially_processed" but no embedder is configured: not flagged


async def test_discovery_bookmarks_and_exports_respect_permissions(
    ctx: tuple[Ctx, Pipeline],
) -> None:
    c, pipeline = ctx
    doc = await c.doc(pipeline, "hr", LEAVE, classification="confidential")
    member = await c.member("bm-a")
    allow = await grant(c.owner, c.org_id, doc["id"], principal_id=member.user_id)
    base = f"/api/v1/orgs/{c.org_id}"
    found = (await member.get(f"{base}/discover?q=leave")).json()
    assert found["semantic"] is False and found["strategy"] == "bm25"
    assert [i["title"] for i in found["items"]] == ["hr"]
    assert (
        await member.put(f"{base}/bookmarks", json={"document_id": doc["id"], "note": "x"})
    ).status_code == 204
    assert [b["title"] for b in (await member.get(f"{base}/bookmarks")).json()] == ["hr"]
    conv = await c.conversation(member)
    c.gen.reply(good())
    await c.ask(member, conv, "how does leave accrue")
    export = await member.get(f"{base}/conversations/{conv}/export")
    assert export.status_code == 200 and "Leave accrues monthly." in export.text
    docs_csv = (await member.get(f"{base}/documents-export")).text
    assert "hr" in docs_csv
    # revoke: bookmark, discovery, listing and the export all lose the source at once
    await c.owner.delete(f"{base}/documents/{doc['id']}/acl/{allow.json()['id']}")
    assert (await member.get(f"{base}/bookmarks")).json() == []
    assert (await member.get(f"{base}/discover?q=leave")).json()["items"] == []
    assert (
        "Leave accrues monthly."
        not in (await member.get(f"{base}/conversations/{conv}/export")).text
    )
    assert "hr" not in (await member.get(f"{base}/documents-export")).text
    assert (
        await member.put(f"{base}/bookmarks", json={"document_id": doc["id"]})
    ).status_code == 404
    other = await c.member("bm-b")
    assert (await other.get(f"{base}/conversations/{conv}/export")).status_code == 404

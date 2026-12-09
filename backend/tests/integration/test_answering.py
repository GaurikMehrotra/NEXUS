"""Grounded answering end to end with a fake generator (Phase 6)."""

from __future__ import annotations

import dataclasses
import json
import uuid
from typing import Any

import pytest

from app.answering.generator import Generation, GeneratorError
from app.answering.service import ABSTENTION_TEXT, EVIDENCE_ONLY_LABEL
from tests.integration.docs_harness import collection, grant, upload
from tests.integration.harness import Actor, World
from tests.integration.ingest_harness import Pipeline

pytestmark = pytest.mark.integration

LEAVE = "Employees accrue leave every month. Unused leave days carry over to next year."


class FakeGenerator:
    provider = "fake"
    model_id = "fake-1"

    def __init__(self) -> None:
        self.replies: list[Any] = []
        self.calls: list[str] = []

    def reply(self, payload: Any) -> None:
        self.replies.append(
            payload if isinstance(payload, str | Exception) else json.dumps(payload)
        )

    async def generate(self, system: str, user: str, *, max_tokens: int) -> Generation:
        self.calls.append(user)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return Generation(item, 100, 20)


def good(marker: str = "P1") -> dict[str, Any]:
    return {
        "statements": [
            {
                "text": "Leave accrues monthly.",
                "kind": "fact",
                "markers": [marker],
                "quotes": ["Employees accrue leave every month"],
            }
        ]
    }


class Ctx:
    def __init__(self, world: World, owner: Actor, org_id: uuid.UUID, col: str, gen: FakeGenerator):
        self.world, self.owner, self.org_id, self.col, self.gen = world, owner, org_id, col, gen

    async def doc(self, pipeline: Pipeline, title: str, body: str, **kw: Any) -> dict[str, Any]:
        r = await upload(
            self.owner,
            self.org_id,
            self.col,
            filename=f"{title}.md",
            data=f"# {title}\n\n{body}\n".encode(),
            title=title,
            **kw,
        )
        assert r.status_code == 201, r.text
        await pipeline.drain()
        doc: dict[str, Any] = r.json()
        return doc

    async def conversation(self, who: Actor) -> str:
        r = await who.post(f"/api/v1/orgs/{self.org_id}/conversations", json={})
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    async def ask(self, who: Actor, conv: str, question: str, **kw: Any) -> Any:
        return await who.post(
            f"/api/v1/orgs/{self.org_id}/conversations/{conv}/messages",
            json={"question": question, **kw},
        )

    async def member(self, name: str) -> Actor:
        a = await self.world.actor(name)
        await a.join(self.owner, self.org_id, "member")
        return a


@pytest.fixture
async def ctx(world: World, keyword_only: Pipeline) -> tuple[Ctx, Pipeline]:
    owner = await world.actor("ans-owner")
    org_id = await owner.create_org()
    col = await collection(owner, org_id)
    gen = FakeGenerator()
    world.app.state.resources = dataclasses.replace(world.app.state.resources, generator=gen)
    return Ctx(world, owner, org_id, col["id"], gen), keyword_only


async def test_generated_answer_validates_and_stores_citations(ctx: tuple[Ctx, Pipeline]) -> None:
    c, pipeline = ctx
    await c.doc(pipeline, "leave", LEAVE)
    member = await c.member("ans-m1")
    conv = await c.conversation(member)
    c.gen.reply(good())
    r = await c.ask(member, conv, "how does leave accrue")
    assert r.status_code == 200, r.text
    msg = r.json()
    assert msg["answer_mode"] == "generated" and msg["status"] == "complete"
    assert msg["input_tokens"] == 100 and msg["output_tokens"] == 20
    [cite] = [x for x in msg["citations"] if x["support"] == "direct"]
    src = await member.get(
        f"/api/v1/orgs/{c.org_id}/conversations/{conv}/messages/{msg['id']}"
        f"/citations/{cite['id']}/source"
    )
    assert src.status_code == 200, src.text
    body = src.json()
    assert (
        body["text"][body["quote_start"] : body["quote_end"]].lower().startswith("employees accrue")
    )
    assert body["document_title"] == "leave" and body["version_no"] == 1


async def test_invented_marker_and_bad_quote_never_become_citations(
    ctx: tuple[Ctx, Pipeline],
) -> None:
    c, pipeline = ctx
    await c.doc(pipeline, "leave", LEAVE)
    member = await c.member("ans-m2")
    conv = await c.conversation(member)
    c.gen.reply(
        {
            "statements": [
                good()["statements"][0],
                {
                    "text": "Bogus.",
                    "kind": "fact",
                    "markers": ["P9"],
                    "quotes": ["not in any passage"],
                },
            ]
        }
    )
    msg = (await c.ask(member, conv, "how does leave accrue")).json()
    # 1 of 2 dropped (>30%) -> abstain, and no citation rows exist for the abstained answer.
    assert msg["answer_mode"] == "abstained" and msg["abstention_reason"] == "validation_failed"
    assert msg["citations"] == []


async def test_malformed_output_retries_once_then_abstains(ctx: tuple[Ctx, Pipeline]) -> None:
    c, pipeline = ctx
    await c.doc(pipeline, "leave", LEAVE)
    member = await c.member("ans-m3")
    conv = await c.conversation(member)
    c.gen.reply("not json")
    c.gen.reply(good())
    assert (await c.ask(member, conv, "leave accrue")).json()["answer_mode"] == "generated"
    c.gen.reply("nope")
    c.gen.reply("still nope")
    msg = (await c.ask(member, conv, "leave accrue")).json()
    assert msg["abstention_reason"] == "validation_failed"
    c.gen.reply(GeneratorError("down"))
    assert (await c.ask(member, conv, "leave accrue")).json()["abstention_reason"] == (
        "provider_unavailable"
    )


async def test_abstention_is_identical_for_filtered_and_absent_evidence(
    ctx: tuple[Ctx, Pipeline],
) -> None:
    """AZ-04: a restricted document must be indistinguishable from no document."""
    c, pipeline = ctx
    await c.doc(pipeline, "salaries", "executive salary bands", classification="restricted")
    member = await c.member("ans-m4")
    conv = await c.conversation(member)
    hidden = (await c.ask(member, conv, "executive salary bands")).json()
    absent = (await c.ask(member, conv, "zebra unicorn quantum")).json()
    assert hidden["abstention_reason"] == absent["abstention_reason"] == "no_evidence"
    assert hidden["content"] == absent["content"] == ABSTENTION_TEXT["no_evidence"]
    assert hidden["answer"] == absent["answer"]
    assert c.gen.calls == []  # the model is never called without authorized evidence


async def test_evidence_only_without_generator(ctx: tuple[Ctx, Pipeline], world: World) -> None:
    c, pipeline = ctx
    world.app.state.resources = dataclasses.replace(world.app.state.resources, generator=None)
    await c.doc(pipeline, "leave", LEAVE)
    member = await c.member("ans-m5")
    conv = await c.conversation(member)
    msg = (await c.ask(member, conv, "how does leave accrue")).json()
    assert msg["answer_mode"] == "evidence_only" and msg["content"] == EVIDENCE_ONLY_LABEL
    assert msg["answer"]["excerpts"] and msg["provider"] is None


async def test_history_is_redacted_after_revocation_and_source_closes(
    ctx: tuple[Ctx, Pipeline],
) -> None:
    """AZ-10 / AZ-11: revoked access hides old answers and their sources immediately."""
    c, pipeline = ctx
    doc = await c.doc(pipeline, "hr", LEAVE, classification="confidential")
    member = await c.member("ans-m6")
    allow = await grant(c.owner, c.org_id, doc["id"], principal_id=member.user_id)
    conv = await c.conversation(member)
    c.gen.reply(good())
    msg = (await c.ask(member, conv, "how does leave accrue")).json()
    assert msg["answer_mode"] == "generated"
    cite = msg["citations"][0]
    url = f"/api/v1/orgs/{c.org_id}/conversations/{conv}"
    revoke = await c.owner.delete(
        f"/api/v1/orgs/{c.org_id}/documents/{doc['id']}/acl/{allow.json()['id']}"
    )
    assert revoke.status_code == 204
    detail = (await member.get(url)).json()
    redacted = next(m for m in detail["messages"] if m["role"] == "assistant")
    assert redacted["redacted"] and redacted["citations"] == [] and redacted["answer"] is None
    assert "accrue" not in redacted["content"]
    src = await member.get(f"{url}/messages/{msg['id']}/citations/{cite['id']}/source")
    assert src.status_code == 404
    # The follow-up is answered under current permissions: nothing to cite -> abstain.
    follow = (await c.ask(member, conv, "and carry over?")).json()
    assert follow["abstention_reason"] == "no_evidence"


async def test_conversations_are_private_and_crud_works(ctx: tuple[Ctx, Pipeline]) -> None:
    c, _ = ctx
    a, b = await c.member("ans-a"), await c.member("ans-b")
    conv = await c.conversation(a)
    base = f"/api/v1/orgs/{c.org_id}/conversations"
    assert (await b.get(f"{base}/{conv}")).status_code == 404
    assert (await c.owner.get(f"{base}/{conv}")).status_code == 404  # admins do not read chats
    assert (await a.patch(f"{base}/{conv}", json={"title": "Leave questions"})).status_code == 200
    found = (await a.get(f"{base}?q=leave%20quest")).json()["items"]
    assert [x["id"] for x in found] == [conv]
    assert (await b.get(f"{base}?q=leave")).json()["items"] == []
    assert (await a.delete(f"{base}/{conv}")).status_code == 204
    assert (await a.get(f"{base}/{conv}")).status_code == 404


async def test_feedback_and_regenerate_and_stop(ctx: tuple[Ctx, Pipeline]) -> None:
    c, pipeline = ctx
    await c.doc(pipeline, "leave", LEAVE)
    m = await c.member("ans-m7")
    conv = await c.conversation(m)
    c.gen.reply(good())
    msg = (await c.ask(m, conv, "how does leave accrue")).json()
    base = f"/api/v1/orgs/{c.org_id}/conversations/{conv}/messages/{msg['id']}"
    fb = await m.put(f"{base}/feedback", json={"rating": "down", "category": "incorrect"})
    assert fb.status_code == 204
    assert (await m.put(f"{base}/feedback", json={"rating": "up"})).status_code == 204
    c.gen.reply(good())
    again = await m.post(f"{base}/regenerate")
    assert again.status_code == 200 and again.json()["id"] != msg["id"]
    detail = (await m.get(f"/api/v1/orgs/{c.org_id}/conversations/{conv}")).json()
    assert [x["role"] for x in detail["messages"]] == ["user", "assistant", "assistant"]
    assert detail["messages"][1]["feedback"] == "up"
    stopped = await m.post(f"{base}/stop")  # already complete: unchanged
    assert stopped.json()["status"] == "complete"


async def test_streaming_emits_validated_final(ctx: tuple[Ctx, Pipeline]) -> None:
    c, pipeline = ctx
    await c.doc(pipeline, "leave", LEAVE)
    m = await c.member("ans-m8")
    conv = await c.conversation(m)
    c.gen.reply(good())
    r = await c.ask(m, conv, "how does leave accrue", stream=True)
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [
        line.removeprefix("event: ") for line in r.text.splitlines() if line.startswith("event:")
    ]
    assert events[0] == "message" and events[-1] == "final"

"""Dashboard metrics and audit export (Phase 8)."""

from __future__ import annotations

import pytest

from tests.integration.docs_harness import collection
from tests.integration.harness import World
from tests.integration.ingest_harness import Pipeline
from tests.integration.test_answering import Ctx, ctx, good  # noqa: F401

pytestmark = pytest.mark.integration


async def test_dashboard_is_admin_only_and_traceable(ctx: tuple[Ctx, Pipeline]) -> None:
    c, pipeline = ctx
    await c.doc(pipeline, "leave", "Employees accrue leave every month.")
    member = await c.member("dash-m")
    conv = await c.conversation(member)
    c.gen.reply(good())
    assert (await c.ask(member, conv, "how does leave accrue")).status_code == 200
    url = f"/api/v1/orgs/{c.org_id}/dashboard"
    assert (await member.get(url)).status_code == 403
    body = (await c.owner.get(url)).json()
    metrics = {m["key"]: m for m in body["metrics"]}
    assert metrics["questions"]["value"] == 1
    assert metrics["searches"]["value"] >= 1
    assert metrics["tokens"]["value"] == 120
    assert metrics["storage_bytes"]["value"] > 0
    assert metrics["active_users"]["value"] == 1
    assert body["documents_by_status"]["counts"]
    assert all("org_id = :org" in m["query"] or "d.org_id" in m["query"] for m in body["metrics"])
    assert (await c.owner.get(url + "?days=0")).status_code == 422


async def test_audit_export_is_csv_audited_and_admin_only(world: World) -> None:
    owner = await world.actor("exp-owner")
    org_id = await owner.create_org()
    await collection(owner, org_id, name="=evil()")
    member = await world.actor("exp-member")
    await member.join(owner, org_id, "member")
    url = f"/api/v1/orgs/{org_id}/audit-events/export"
    assert (await member.get(url)).status_code == 403
    r = await owner.get(url)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.text.splitlines()[0].startswith("id,time,actor,action")
    again = await owner.get(url + "?action=audit.")
    assert "audit.exported" in again.text
    assert "\n=" not in r.text and ",=" not in r.text  # no cell starts with a formula character

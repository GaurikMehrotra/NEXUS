"""Departments, groups, group membership and the audit log."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.harness import World, as_superuser


async def _epoch(engine: AsyncEngine, org_id: uuid.UUID) -> int:
    rows = await as_superuser(
        engine, "SELECT acl_epoch FROM nexus.organizations WHERE id = :o", o=org_id
    )
    return int(rows[0].acl_epoch)


async def test_department_crud(world: World) -> None:
    owner, member = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    await member.join(owner, org_id)
    base = f"/api/v1/orgs/{org_id}/departments"
    created = await owner.post(base, json={"name": "Finance"})
    assert created.status_code == 201
    dept_id = created.json()["id"]
    clash = await owner.post(base, json={"name": "  finance "})
    assert clash.status_code == 409
    assert clash.json()["type"] == "nexus:errors/name-taken"
    assert (await owner.post(base, json={"name": ""})).status_code == 422
    renamed = await owner.patch(f"{base}/{dept_id}", json={"name": "Treasury"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Treasury"
    # Members may read the department list; only admins change it.
    assert [d["name"] for d in (await member.get(base)).json()["items"]] == ["Treasury"]
    assert (await member.post(base, json={"name": "Ops"})).status_code == 403
    assert (await member.patch(f"{base}/{dept_id}", json={"name": "X"})).status_code == 403
    assert (await member.delete(f"{base}/{dept_id}")).status_code == 403
    assert (await owner.delete(f"{base}/{dept_id}")).status_code == 204
    assert (await owner.delete(f"{base}/{dept_id}")).status_code == 404
    assert (await owner.patch(f"{base}/{uuid.uuid4()}", json={"name": "X"})).status_code == 404
    actions = [
        e["action"]
        for e in (
            await owner.get(f"/api/v1/orgs/{org_id}/audit-events", params={"action": "department."})
        ).json()["items"]
    ]
    assert actions == ["department.deleted", "department.renamed", "department.created"]


async def test_group_crud_and_membership(world: World, superuser_engine: AsyncEngine) -> None:
    owner, member = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    m = await member.join(owner, org_id)
    base = f"/api/v1/orgs/{org_id}/groups"
    group = await owner.post(base, json={"name": "Auditors", "description": "Read audits"})
    assert group.status_code == 201
    group_id = group.json()["id"]
    assert group.json()["member_count"] == 0
    assert (await owner.post(base, json={"name": "AUDITORS"})).status_code == 409

    before = await _epoch(superuser_engine, org_id)
    assert (await owner.put(f"{base}/{group_id}/members/{m}")).status_code == 204
    assert (await owner.put(f"{base}/{group_id}/members/{m}")).status_code == 204  # idempotent
    assert await _epoch(superuser_engine, org_id) == before + 1
    listed = (await owner.get(base)).json()["items"]
    assert listed[0]["member_count"] == 1
    members = (await owner.get(f"{base}/{group_id}/members")).json()["items"]
    assert [x["membership_id"] for x in members] == [str(m)]

    updated = await owner.patch(f"{base}/{group_id}", json={"description": "Reads audit logs"})
    assert updated.json()["description"] == "Reads audit logs"
    assert updated.json()["name"] == "Auditors"

    assert (await owner.delete(f"{base}/{group_id}/members/{m}")).status_code == 204
    assert (await owner.delete(f"{base}/{group_id}/members/{m}")).status_code == 404
    assert await _epoch(superuser_engine, org_id) == before + 2

    # Non-admins cannot see or change groups.
    assert (await member.get(base)).status_code == 403
    assert (await member.put(f"{base}/{group_id}/members/{m}")).status_code == 403

    assert (await owner.delete(f"{base}/{group_id}")).status_code == 204
    assert (await owner.get(f"{base}/{group_id}/members")).status_code == 404


async def test_removing_a_member_removes_their_group_memberships(world: World) -> None:
    owner, member = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    m = await member.join(owner, org_id)
    group_id = (await owner.post(f"/api/v1/orgs/{org_id}/groups", json={"name": "G"})).json()["id"]
    await owner.put(f"/api/v1/orgs/{org_id}/groups/{group_id}/members/{m}")
    await owner.delete(f"/api/v1/orgs/{org_id}/members/{m}")
    groups = (await owner.get(f"/api/v1/orgs/{org_id}/groups")).json()["items"]
    assert groups[0]["member_count"] == 0


async def test_group_membership_cannot_cross_organizations(world: World) -> None:
    alice, bob = await world.actor(), await world.actor()
    org_a, org_b = await alice.create_org(), await bob.create_org()
    group_a = (await alice.post(f"/api/v1/orgs/{org_a}/groups", json={"name": "G"})).json()["id"]
    bob_membership_in_b = bob.memberships[org_b]
    response = await alice.put(
        f"/api/v1/orgs/{org_a}/groups/{group_a}/members/{bob_membership_in_b}"
    )
    assert response.status_code == 404


async def test_audit_log_filters_and_pagination(world: World) -> None:
    owner, member = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    m = await member.join(owner, org_id)
    for role in ("viewer", "manager", "member"):
        await owner.patch(f"/api/v1/orgs/{org_id}/members/{m}", json={"role": role})
    url = f"/api/v1/orgs/{org_id}/audit-events"

    everything = (await owner.get(url)).json()["items"]
    assert [e["action"] for e in everything][-1] == "organization.created"
    assert all(e["decision"] == "not_applicable" for e in everything)
    assert all(e["request_id"] for e in everything)

    updates = (await owner.get(url, params={"action": "membership.updated", "limit": 2})).json()
    assert len(updates["items"]) == 2
    assert updates["next_cursor"]
    rest = (
        await owner.get(
            url, params={"action": "membership.updated", "cursor": updates["next_cursor"]}
        )
    ).json()
    assert len(rest["items"]) == 1
    assert rest["next_cursor"] is None

    by_target = (await owner.get(url, params={"target_id": str(m)})).json()["items"]
    assert {e["action"] for e in by_target} == {"membership.updated"}
    by_actor = (await owner.get(url, params={"actor_user_id": str(member.user_id)})).json()["items"]
    assert {e["action"] for e in by_actor} == {"invitation.accepted"}
    assert by_actor[0]["actor_display_name"]

    future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert (await owner.get(url, params={"since": future})).json()["items"] == []
    assert len((await owner.get(url, params={"until": future})).json()["items"]) == len(everything)

    assert (await owner.get(url, params={"action": "Bad Action"})).status_code == 422
    assert (await member.get(url)).status_code == 403


async def test_audit_events_carry_no_secrets(world: World) -> None:
    owner = await world.actor()
    org_id = await owner.create_org()
    created = await owner.invite(org_id, "secret.keeper@example.com")
    events = (await owner.get(f"/api/v1/orgs/{org_id}/audit-events")).json()["items"]
    assert created["token"] not in str(events)
    assert owner.token not in str(events)

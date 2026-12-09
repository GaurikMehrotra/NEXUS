"""Organizations and memberships: creation, roles, the active-owner invariant,
suspension and leaving."""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app
from tests.conftest import make_settings
from tests.integration.harness import World, as_superuser, unique, world_for


async def acl_epoch(engine: AsyncEngine, org_id: uuid.UUID) -> int:
    rows = await as_superuser(
        engine, "SELECT acl_epoch FROM nexus.organizations WHERE id = :o", o=org_id
    )
    return int(rows[0].acl_epoch)


# --- organizations ---------------------------------------------------------------------


async def test_creator_becomes_owner(world: World) -> None:
    alice = await world.actor("alice")
    slug = unique("acme-")
    response = await alice.post("/api/v1/orgs", json={"name": "Acme Corp", "slug": slug})
    assert response.status_code == 201
    body = response.json()
    assert body["role"] == "owner"
    assert body["status"] == "active"
    assert body["slug"] == slug
    mine = (await alice.get("/api/v1/me/organizations")).json()
    assert [o["id"] for o in mine] == [body["id"]]
    org = await alice.get(f"/api/v1/orgs/{body['id']}")
    assert org.status_code == 200
    assert org.json()["your_role"] == "owner"
    assert org.headers["etag"]


async def test_slug_rules(world: World) -> None:
    alice = await world.actor()
    for slug in ("ab", "-abc", "abc-", "ABC", "a--b", "a" * 41, "a_b"):
        response = await alice.post("/api/v1/orgs", json={"name": "X", "slug": slug})
        assert response.status_code == 422, slug
    slug = unique("dup-")
    assert (await alice.post("/api/v1/orgs", json={"name": "X", "slug": slug})).status_code == 201
    bob = await world.actor()
    clash = await bob.post("/api/v1/orgs", json={"name": "Y", "slug": slug})
    assert clash.status_code == 409
    assert clash.json()["type"] == "nexus:errors/slug-taken"


async def test_organization_limit_per_user() -> None:
    async for world in world_for(create_app(make_settings(max_organizations_per_user=2))):
        alice = await world.actor()
        await alice.create_org()
        await alice.create_org()
        response = await alice.post("/api/v1/orgs", json={"name": "X", "slug": unique("org-")})
        assert response.status_code == 409
        assert response.json()["type"] == "nexus:errors/organization-limit"


async def test_rename_with_if_match(world: World) -> None:
    alice = await world.actor()
    org_id = await alice.create_org("Old")
    etag = (await alice.get(f"/api/v1/orgs/{org_id}")).headers["etag"]
    renamed = await alice.patch(
        f"/api/v1/orgs/{org_id}", json={"name": "New"}, headers={"If-Match": etag}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "New"
    stale = await alice.patch(
        f"/api/v1/orgs/{org_id}", json={"name": "Newer"}, headers={"If-Match": etag}
    )
    assert stale.status_code == 412
    assert (await alice.get(f"/api/v1/orgs/{org_id}")).json()["name"] == "New"


async def test_only_admins_rename(world: World) -> None:
    alice, bob = await world.actor(), await world.actor()
    org_id = await alice.create_org()
    await bob.join(alice, org_id, "manager")
    response = await bob.patch(f"/api/v1/orgs/{org_id}", json={"name": "Mine"})
    assert response.status_code == 403


async def test_org_body_cannot_set_tenant_or_role_fields(world: World) -> None:
    alice = await world.actor()
    org_id = await alice.create_org()
    for body in ({"name": "X", "id": str(uuid.uuid4())}, {"name": "X", "acl_epoch": 0}):
        assert (await alice.patch(f"/api/v1/orgs/{org_id}", json=body)).status_code == 422


# --- members --------------------------------------------------------------------------


async def test_member_list_fields_depend_on_role(world: World) -> None:
    alice, bob = await world.actor(), await world.actor()
    org_id = await alice.create_org()
    await bob.join(alice, org_id, "member")
    as_admin = (await alice.get(f"/api/v1/orgs/{org_id}/members")).json()["items"]
    as_member = (await bob.get(f"/api/v1/orgs/{org_id}/members")).json()["items"]
    assert {m["email"] for m in as_admin} == {alice.email, bob.email}
    assert all(m["email"] is None and m["status"] is None for m in as_member)
    assert {m["display_name"] for m in as_member} == {m["display_name"] for m in as_admin}


async def test_member_pagination(world: World) -> None:
    alice = await world.actor()
    org_id = await alice.create_org()
    for _ in range(3):
        await (await world.actor()).join(alice, org_id)
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = (await alice.get(f"/api/v1/orgs/{org_id}/members", params=params)).json()
        seen += [m["membership_id"] for m in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == 4
    for bad in ("nope", "W10", "eyJhIjoxfQ"):
        response = await alice.get(f"/api/v1/orgs/{org_id}/members", params={"cursor": bad})
        assert response.status_code == 422, bad
    assert (
        await alice.get(f"/api/v1/orgs/{org_id}/members", params={"limit": 101})
    ).status_code == 422


async def test_role_change_is_audited_and_bumps_acl_epoch(
    world: World, superuser_engine: AsyncEngine
) -> None:
    alice, bob = await world.actor(), await world.actor()
    org_id = await alice.create_org()
    membership = await bob.join(alice, org_id)
    before = await acl_epoch(superuser_engine, org_id)
    response = await alice.patch(
        f"/api/v1/orgs/{org_id}/members/{membership}", json={"role": "manager"}
    )
    assert response.status_code == 200
    assert response.json()["role"] == "manager"
    assert await acl_epoch(superuser_engine, org_id) == before + 1
    events = (
        await alice.get(
            f"/api/v1/orgs/{org_id}/audit-events", params={"action": "membership.updated"}
        )
    ).json()["items"]
    assert events[0]["metadata"]["before"]["role"] == "member"
    assert events[0]["metadata"]["after"]["role"] == "manager"


async def test_member_update_if_match(world: World) -> None:
    alice, bob = await world.actor(), await world.actor()
    org_id = await alice.create_org()
    membership = await bob.join(alice, org_id)
    url = f"/api/v1/orgs/{org_id}/members/{membership}"
    first = await alice.patch(url, json={"role": "viewer"}, headers={"If-Match": '"stale"'})
    assert first.status_code == 412
    listed = (await alice.get(f"/api/v1/orgs/{org_id}/members")).json()["items"]
    etag = next(m["etag"] for m in listed if m["membership_id"] == str(membership))
    assert (
        await alice.patch(url, json={"role": "viewer"}, headers={"If-Match": etag})
    ).status_code == 200


async def test_admins_cannot_touch_owners(world: World) -> None:
    owner, admin = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    await admin.join(owner, org_id, "admin")
    owner_membership = owner.memberships[org_id]
    for body in ({"role": "member"}, {"status": "suspended"}):
        response = await admin.patch(f"/api/v1/orgs/{org_id}/members/{owner_membership}", json=body)
        assert response.status_code == 403, body
    assert (
        await admin.delete(f"/api/v1/orgs/{org_id}/members/{owner_membership}")
    ).status_code == 403
    # ...nor make anyone, including themselves, an owner.
    self_promote = await admin.patch(
        f"/api/v1/orgs/{org_id}/members/{admin.memberships[org_id]}", json={"role": "owner"}
    )
    assert self_promote.status_code == 403


async def test_owners_cannot_be_invited(world: World) -> None:
    owner = await world.actor()
    org_id = await owner.create_org()
    response = await owner.post(
        f"/api/v1/orgs/{org_id}/invitations",
        json={"email": "x@example.com", "role": "owner"},
        headers={"Idempotency-Key": unique()},
    )
    assert response.status_code == 422


async def test_non_admins_cannot_manage_members(world: World) -> None:
    owner, manager, member = await world.actor(), await world.actor(), await world.actor()
    org_id = await owner.create_org()
    await manager.join(owner, org_id, "manager")
    m = await member.join(owner, org_id)
    for actor in (manager, member):
        response = await actor.patch(f"/api/v1/orgs/{org_id}/members/{m}", json={"role": "viewer"})
        assert response.status_code == 403
        assert (
            await actor.delete(f"/api/v1/orgs/{org_id}/members/{owner.memberships[org_id]}")
        ).status_code == 403


async def test_last_active_owner_is_protected(world: World) -> None:
    owner = await world.actor()
    org_id = await owner.create_org()
    me = owner.memberships[org_id]
    for request in (
        owner.patch(f"/api/v1/orgs/{org_id}/members/{me}", json={"role": "admin"}),
        owner.delete(f"/api/v1/orgs/{org_id}/members/{me}"),  # leaving
    ):
        response = await request
        assert response.status_code == 409
        assert response.json()["type"] == "nexus:errors/last-owner"
    assert (await owner.get(f"/api/v1/orgs/{org_id}")).json()["your_role"] == "owner"


async def test_ownership_transfer_then_step_down(world: World) -> None:
    owner, successor = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    successor_membership = await successor.join(owner, org_id, "admin")
    promote = await owner.patch(
        f"/api/v1/orgs/{org_id}/members/{successor_membership}", json={"role": "owner"}
    )
    assert promote.status_code == 200
    step_down = await owner.patch(
        f"/api/v1/orgs/{org_id}/members/{owner.memberships[org_id]}", json={"role": "member"}
    )
    assert step_down.status_code == 200


async def test_suspended_owner_does_not_count(world: World) -> None:
    owner, second = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    second_membership = await second.join(owner, org_id, "admin")
    await owner.patch(f"/api/v1/orgs/{org_id}/members/{second_membership}", json={"role": "owner"})
    suspend = await owner.patch(
        f"/api/v1/orgs/{org_id}/members/{second_membership}", json={"status": "suspended"}
    )
    assert suspend.status_code == 200
    leave = await owner.delete(f"/api/v1/orgs/{org_id}/members/{owner.memberships[org_id]}")
    assert leave.status_code == 409  # the only *active* owner


async def test_two_owners_demoting_each_other_concurrently_keep_one_owner(
    world: World, superuser_engine: AsyncEngine
) -> None:
    a, b = await world.actor(), await world.actor()
    org_id = await a.create_org()
    b_membership = await b.join(a, org_id, "admin")
    await a.patch(f"/api/v1/orgs/{org_id}/members/{b_membership}", json={"role": "owner"})
    a_membership = a.memberships[org_id]
    responses = await asyncio.gather(
        a.patch(f"/api/v1/orgs/{org_id}/members/{b_membership}", json={"role": "member"}),
        b.patch(f"/api/v1/orgs/{org_id}/members/{a_membership}", json={"role": "member"}),
    )
    statuses = sorted(r.status_code for r in responses)
    assert statuses[0] == 200
    assert statuses[1] in (403, 404, 409), [r.text for r in responses]  # never two 200s
    owners = await as_superuser(
        superuser_engine,
        "SELECT count(*) AS n FROM nexus.memberships "
        "WHERE org_id = :o AND role = 'owner' AND status = 'active'",
        o=org_id,
    )
    assert owners[0].n == 1


async def test_cannot_suspend_yourself(world: World) -> None:
    owner, admin = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    m = await admin.join(owner, org_id, "admin")
    response = await admin.patch(f"/api/v1/orgs/{org_id}/members/{m}", json={"status": "suspended"})
    assert response.status_code == 409


async def test_suspended_member_sees_nothing_az16(world: World) -> None:
    owner, member = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    m = await member.join(owner, org_id)
    await owner.patch(f"/api/v1/orgs/{org_id}/members/{m}", json={"status": "suspended"})
    for url in (
        f"/api/v1/orgs/{org_id}",
        f"/api/v1/orgs/{org_id}/members",
        f"/api/v1/orgs/{org_id}/departments",
    ):
        response = await member.get(url)
        assert response.status_code == 404, url
    assert (await member.delete(f"/api/v1/orgs/{org_id}/members/{m}")).status_code == 404
    # The member can still see that the membership exists, and why.
    mine = (await member.get("/api/v1/me/organizations")).json()
    assert [(o["id"], o["status"]) for o in mine] == [(str(org_id), "suspended")]
    # Reactivation restores access.
    await owner.patch(f"/api/v1/orgs/{org_id}/members/{m}", json={"status": "active"})
    assert (await member.get(f"/api/v1/orgs/{org_id}")).status_code == 200
    actions = [
        e["action"]
        for e in (
            await owner.get(f"/api/v1/orgs/{org_id}/audit-events", params={"action": "membership."})
        ).json()["items"]
    ]
    assert actions[:2] == ["membership.reactivated", "membership.suspended"]


async def test_member_can_leave_and_admin_can_remove(world: World) -> None:
    owner, leaver, removed = await world.actor(), await world.actor(), await world.actor()
    org_id = await owner.create_org()
    leaver_m = await leaver.join(owner, org_id)
    removed_m = await removed.join(owner, org_id)
    assert (await leaver.delete(f"/api/v1/orgs/{org_id}/members/{leaver_m}")).status_code == 204
    assert (await owner.delete(f"/api/v1/orgs/{org_id}/members/{removed_m}")).status_code == 204
    for actor in (leaver, removed):
        assert (await actor.get(f"/api/v1/orgs/{org_id}")).status_code == 404
    events = (
        await owner.get(f"/api/v1/orgs/{org_id}/audit-events", params={"action": "membership."})
    ).json()
    assert [e["action"] for e in events["items"][:2]] == ["membership.removed", "membership.left"]


async def test_member_cannot_remove_others(world: World) -> None:
    owner, a, b = await world.actor(), await world.actor(), await world.actor()
    org_id = await owner.create_org()
    await a.join(owner, org_id)
    b_m = await b.join(owner, org_id)
    assert (await a.delete(f"/api/v1/orgs/{org_id}/members/{b_m}")).status_code == 403


async def test_department_assignment(world: World) -> None:
    owner, member = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    m = await member.join(owner, org_id)
    dept = (await owner.post(f"/api/v1/orgs/{org_id}/departments", json={"name": "Legal"})).json()
    assigned = await owner.patch(
        f"/api/v1/orgs/{org_id}/members/{m}", json={"department_id": dept["id"]}
    )
    assert assigned.json()["department_id"] == dept["id"]
    missing = await owner.patch(
        f"/api/v1/orgs/{org_id}/members/{m}", json={"department_id": str(uuid.uuid4())}
    )
    assert missing.status_code == 422
    # Deleting the department clears the assignment but keeps the member.
    assert (
        await owner.delete(f"/api/v1/orgs/{org_id}/departments/{dept['id']}")
    ).status_code == 204
    members = (await owner.get(f"/api/v1/orgs/{org_id}/members")).json()["items"]
    assert next(x for x in members if x["membership_id"] == str(m))["department_id"] is None

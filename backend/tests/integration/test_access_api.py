"""ACL editor, permission preview, elevation and the AZ security matrix (Phase 3)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.docs_harness import collection, document, grant, titles, upload
from tests.integration.harness import Actor, World, as_superuser, unique


class Team:
    """An organization with one person per role."""

    def __init__(self, owner: Actor, org_id: uuid.UUID, people: dict[str, Actor]) -> None:
        self.owner, self.org_id, self.people = owner, org_id, people

    def __getitem__(self, name: str) -> Actor:
        return self.people[name]

    @property
    def base(self) -> str:
        return f"/api/v1/orgs/{self.org_id}"


async def make_team(world: World) -> Team:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    people = {"owner": owner}
    for role in ("admin", "manager", "member", "viewer"):
        person = await world.actor(role)
        await person.join(owner, org_id, role)
        people[role] = person
    other = await world.actor("colleague")
    await other.join(owner, org_id, "member")
    people["colleague"] = other
    return Team(owner, org_id, people)


async def confidential(team: Team, *, title: str = "HR file") -> dict[str, Any]:
    col = await collection(team.owner, team.org_id)
    return await document(
        team.owner, team.org_id, col["id"], title=title, classification="confidential"
    )


# --- grants ---------------------------------------------------------------------------------


async def test_document_grant_lifecycle_with_revocation_history(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    assert await titles(team["member"], team.org_id) == []
    created = await grant(team.owner, team.org_id, doc["id"], principal_id=team["member"].user_id)
    assert created.status_code == 201, created.text
    assert created.json()["principal_name"]  # resolved display name
    assert await titles(team["member"], team.org_id) == ["HR file"]

    again = await grant(team.owner, team.org_id, doc["id"], principal_id=team["member"].user_id)
    assert again.status_code == 409 and again.json()["type"].endswith("grant-exists")

    acl = f"{team.base}/documents/{doc['id']}/acl"
    revoked = await team.owner.delete(f"{acl}/{created.json()['id']}")
    assert revoked.status_code == 204
    assert await titles(team["member"], team.org_id) == []  # takes effect on the next request
    history = (await team.owner.get(acl)).json()
    assert [(g["revoked_at"] is not None) for g in history] == [True]
    assert history[0]["revoked_by"] == str(team.owner.user_id)
    assert (await team.owner.delete(f"{acl}/{created.json()['id']}")).status_code == 404
    # revoked grants can be created again (history is kept, the active set is unique)
    assert (
        await grant(team.owner, team.org_id, doc["id"], principal_id=team["member"].user_id)
    ).status_code == 201


@pytest.mark.parametrize("kind", ["group", "department", "role"])
async def test_grants_work_for_groups_departments_and_roles(world: World, kind: str) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    member = team["member"]
    if kind == "group":
        group = (await team.owner.post(f"{team.base}/groups", json={"name": unique("g")})).json()
        await team.owner.put(
            f"{team.base}/groups/{group['id']}/members/{member.memberships[team.org_id]}"
        )
        response = await grant(
            team.owner, team.org_id, doc["id"], principal_type="group", principal_id=group["id"]
        )
    elif kind == "department":
        dept = (
            await team.owner.post(f"{team.base}/departments", json={"name": unique("d")})
        ).json()
        await team.owner.patch(
            f"{team.base}/members/{member.memberships[team.org_id]}",
            json={"department_id": dept["id"]},
        )
        response = await grant(
            team.owner, team.org_id, doc["id"], principal_type="department", principal_id=dept["id"]
        )
    else:
        response = await grant(
            team.owner, team.org_id, doc["id"], principal_type="role", principal_role="member"
        )
    assert response.status_code == 201, response.text
    assert await titles(member, team.org_id) == ["HR file"]
    assert await titles(team["colleague"], team.org_id) == (["HR file"] if kind == "role" else [])


async def test_viewer_cannot_be_given_contribute_or_manage_az17(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    for permission in ("contribute", "manage"):
        user_grant = await grant(
            team.owner,
            team.org_id,
            doc["id"],
            principal_id=team["viewer"].user_id,
            permission=permission,
        )
        assert user_grant.status_code == 422 and user_grant.json()["type"].endswith(
            "viewer-restriction"
        )
        role_grant = await grant(
            team.owner,
            team.org_id,
            doc["id"],
            principal_type="role",
            principal_role="viewer",
            permission=permission,
        )
        assert role_grant.status_code == 422
    # read is fine, and so is denying a viewer something
    assert (
        await grant(team.owner, team.org_id, doc["id"], principal_id=team["viewer"].user_id)
    ).status_code == 201
    assert (
        await grant(
            team.owner,
            team.org_id,
            doc["id"],
            principal_id=team["viewer"].user_id,
            permission="manage",
            effect="deny",
        )
    ).status_code == 201


async def test_grant_principals_must_belong_to_the_organization(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    stranger = await world.actor("stranger")
    for body in (
        {"principal_type": "user", "principal_id": str(stranger.user_id)},
        {"principal_type": "group", "principal_id": str(uuid.uuid4())},
        {"principal_type": "department", "principal_id": str(uuid.uuid4())},
    ):
        response = await team.owner.post(
            f"{team.base}/documents/{doc['id']}/acl",
            json={**body, "permission": "read", "effect": "allow"},
        )
        assert response.status_code == 422, body
    malformed = await team.owner.post(
        f"{team.base}/documents/{doc['id']}/acl",
        json={"principal_type": "role", "principal_id": str(uuid.uuid4()), "permission": "read"},
    )
    assert malformed.status_code == 422


async def test_deny_beats_allow_through_the_api_az08(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    group = (await team.owner.post(f"{team.base}/groups", json={"name": unique("g")})).json()
    await team.owner.put(
        f"{team.base}/groups/{group['id']}/members/{team['member'].memberships[team.org_id]}"
    )
    await grant(
        team.owner, team.org_id, doc["id"], principal_type="group", principal_id=group["id"]
    )
    assert await titles(team["member"], team.org_id) == ["HR file"]
    await grant(
        team.owner, team.org_id, doc["id"], principal_id=team["member"].user_id, effect="deny"
    )
    assert await titles(team["member"], team.org_id) == []


async def test_restricted_documents_ignore_collection_grants_az09(world: World) -> None:
    team = await make_team(world)
    col = await collection(team.owner, team.org_id)
    secret = await document(
        team.owner, team.org_id, col["id"], title="Board minutes", classification="restricted"
    )
    open_doc = await document(
        team.owner, team.org_id, col["id"], title="Handbook", classification="confidential"
    )
    response = await team.owner.post(
        f"{team.base}/collections/{col['id']}/acl",
        json={"principal_type": "role", "principal_role": "member", "permission": "read"},
    )
    assert response.status_code == 201
    assert await titles(team["member"], team.org_id) == ["Handbook"]
    assert secret["title"] == "Board minutes" and open_doc["title"] == "Handbook"


async def test_acl_requires_manage_and_hides_documents_otherwise(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    acl = f"{team.base}/documents/{doc['id']}/acl"
    # A member who cannot even see the document gets 404, not 403 (non-disclosure).
    assert (await team["member"].get(acl)).status_code == 404
    assert (
        await grant(team["member"], team.org_id, doc["id"], principal_id=team["colleague"].user_id)
    ).status_code == 404
    # A member who can read it but does not manage it gets 403.
    await grant(team.owner, team.org_id, doc["id"], principal_id=team["member"].user_id)
    assert (await team["member"].get(acl)).status_code == 403
    # A document owner manages their own document's ACL.
    col = await collection(team.owner, team.org_id)
    await team.owner.post(
        f"{team.base}/collections/{col['id']}/acl",
        json={
            "principal_type": "user",
            "principal_id": str(team["member"].user_id),
            "permission": "contribute",
        },
    )
    mine = await document(team["member"], team.org_id, col["id"], classification="restricted")
    assert (
        await grant(team["member"], team.org_id, mine["id"], principal_id=team["colleague"].user_id)
    ).status_code == 201
    assert await titles(team["colleague"], team.org_id) == [mine["title"]]


async def test_collection_manager_edits_the_collection_acl(world: World) -> None:
    team = await make_team(world)
    col = await collection(team["manager"], team.org_id)
    created = await team["manager"].post(
        f"{team.base}/collections/{col['id']}/acl",
        json={
            "principal_type": "user",
            "principal_id": str(team["member"].user_id),
            "permission": "contribute",
        },
    )
    assert created.status_code == 201
    assert (await upload(team["member"], team.org_id, col["id"])).status_code == 201
    other = await collection(team.owner, team.org_id)
    assert (
        await team["manager"].get(f"{team.base}/collections/{other['id']}/acl")
    ).status_code == 404
    acl = (await team["manager"].get(f"{team.base}/collections/{col['id']}/acl")).json()
    assert {g["permission"] for g in acl} == {"manage", "contribute"}
    assert (
        await team["manager"].delete(
            f"{team.base}/collections/{col['id']}/acl/{created.json()['id']}"
        )
    ).status_code == 204


# --- self-grant guard (AZ-15) ---------------------------------------------------------------------


async def test_admin_cannot_grant_themselves_read_az15(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    admin = team["admin"]
    for response in (
        await grant(admin, team.org_id, doc["id"], principal_id=admin.user_id),
        await grant(admin, team.org_id, doc["id"], principal_type="role", principal_role="admin"),
    ):
        assert response.status_code == 403
        assert response.json()["type"].endswith("self-grant-blocked")
    assert await titles(admin, team.org_id, q="HR") == ["HR file"]  # still listed (manageable) ...
    listed = (await admin.get(f"{team.base}/documents")).json()["items"][0]
    assert listed["access"]["readable"] is False  # ... but not readable


async def test_admin_cannot_join_a_group_that_has_access_az15(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    group = (await team.owner.post(f"{team.base}/groups", json={"name": unique("hr")})).json()
    await grant(
        team.owner, team.org_id, doc["id"], principal_type="group", principal_id=group["id"]
    )
    admin = team["admin"]
    blocked = await admin.put(
        f"{team.base}/groups/{group['id']}/members/{admin.memberships[team.org_id]}"
    )
    assert blocked.status_code == 403 and blocked.json()["type"].endswith("self-grant-blocked")
    members = (await admin.get(f"{team.base}/groups/{group['id']}/members")).json()["items"]
    assert members == []  # rolled back
    # adding somebody else is fine
    assert (
        await admin.put(
            f"{team.base}/groups/{group['id']}/members/{team['member'].memberships[team.org_id]}"
        )
    ).status_code == 204


async def test_admin_cannot_reach_content_by_changing_their_own_department_az15(
    world: World,
) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    dept = (await team.owner.post(f"{team.base}/departments", json={"name": unique("d")})).json()
    await grant(
        team.owner, team.org_id, doc["id"], principal_type="department", principal_id=dept["id"]
    )
    admin = team["admin"]
    response = await admin.patch(
        f"{team.base}/members/{admin.memberships[team.org_id]}", json={"department_id": dept["id"]}
    )
    assert response.status_code == 403 and response.json()["type"].endswith("self-grant-blocked")


async def test_admin_cannot_unlock_content_by_removing_a_deny_or_reclassifying(
    world: World,
) -> None:
    team = await make_team(world)
    col = await collection(team.owner, team.org_id)
    doc = await document(
        team.owner, team.org_id, col["id"], title="Payroll", classification="internal"
    )
    admin = team["admin"]
    deny = await grant(
        team.owner, team.org_id, doc["id"], principal_id=admin.user_id, effect="deny"
    )
    assert deny.status_code == 201
    acl = f"{team.base}/documents/{doc['id']}/acl"
    blocked = await admin.delete(f"{acl}/{deny.json()['id']}")
    assert blocked.status_code == 403  # would restore the admin's own read access
    # Locking the other way is fine: restrict, then try to relax
    restricted = await admin.patch(
        f"{team.base}/documents/{doc['id']}", json={"classification": "restricted"}
    )
    assert restricted.status_code == 200
    relax = await admin.patch(
        f"{team.base}/documents/{doc['id']}", json={"classification": "public"}
    )
    assert relax.status_code == 200  # still denied by the explicit deny, so no gain
    assert (await team.owner.delete(f"{acl}/{deny.json()['id']}")).status_code == 204


async def test_the_guard_does_not_block_changes_that_do_not_help_the_actor(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    assert (
        await grant(team["admin"], team.org_id, doc["id"], principal_id=team["member"].user_id)
    ).status_code == 201


# --- permission preview ------------------------------------------------------------------------------


async def test_permission_preview_explains_the_decision(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    url = f"{team.base}/documents/{doc['id']}/access-preview"
    denied = (await team.owner.get(url, params={"user_id": str(team["member"].user_id)})).json()
    assert denied["read"] == {
        "allowed": False,
        "step": 9,
        "reason": "No rule grants this permission.",
        "via_elevation": False,
    }
    assert denied["role"] == "member"
    # the collection creator's own grants are listed, but none of them applies to the member
    assert [g for g in denied["grants"] if g["applies_to_user"]] == []

    await grant(team.owner, team.org_id, doc["id"], principal_id=team["member"].user_id)
    allowed = (await team.owner.get(url, params={"user_id": str(team["member"].user_id)})).json()
    assert allowed["read"]["allowed"] is True and allowed["read"]["step"] == 6
    assert [g["principal_name"] for g in allowed["grants"] if g["applies_to_user"]] == [
        allowed["display_name"]
    ]
    others = (await team.owner.get(url, params={"user_id": str(team["colleague"].user_id)})).json()
    assert others["read"]["allowed"] is False
    assert not any(g["applies_to_user"] for g in others["grants"])

    admin_view = (await team.owner.get(url, params={"user_id": str(team["admin"].user_id)})).json()
    assert admin_view["manage"]["allowed"] is True and admin_view["read"]["allowed"] is False

    assert (
        await team["member"].get(url, params={"user_id": str(team["member"].user_id)})
    ).status_code in {403, 404}
    assert (await team.owner.get(url, params={"user_id": str(uuid.uuid4())})).status_code == 404


# --- elevation (AZ-05, AZ-06, AZ-07) ------------------------------------------------------------------


async def elevate(actor: Actor, team: Team, doc_id: str, **overrides: object) -> httpx.Response:
    return await actor.post(
        f"{team.base}/elevations",
        json={"document_id": doc_id, "reason": "Investigating a payroll complaint", **overrides},
    )


async def test_elevation_lets_an_admin_read_with_an_audit_trail_az06(
    world: World, superuser_engine: AsyncEngine
) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    admin = team["admin"]
    version_id = doc["latest_version"]["id"]
    download = f"{team.base}/documents/{doc['id']}/versions/{version_id}/download"
    assert (await admin.post(download)).status_code == 403  # AZ-05 before elevating

    created = await elevate(admin, team, doc["id"], duration_minutes=30)
    assert created.status_code == 201, created.text
    assert created.json()["state"] == "active" and created.json()["target_title"] == "HR file"
    assert (await admin.post(download)).status_code == 200
    listed = (await admin.get(f"{team.base}/documents")).json()["items"][0]
    assert listed["access"]["readable"] is True

    events = await as_superuser(
        superuser_engine,
        "SELECT action, via_elevation FROM nexus.audit_events WHERE org_id = :o "
        "AND action IN ('elevation.granted', 'document.downloaded') ORDER BY id",
        o=team.org_id,
    )
    assert [(e.action, e.via_elevation) for e in events] == [
        ("elevation.granted", False),
        ("document.downloaded", True),
    ]
    # other people are unaffected by the admin's elevation
    assert await titles(team["member"], team.org_id) == []


async def test_elevation_requires_a_reason_a_known_target_and_an_admin_role(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    assert (await elevate(team["admin"], team, doc["id"], reason="short")).status_code == 422
    assert (await elevate(team["admin"], team, doc["id"], duration_minutes=1441)).status_code == 422
    assert (await elevate(team["admin"], team, doc["id"], duration_minutes=0)).status_code == 422
    assert (await elevate(team["admin"], team, str(uuid.uuid4()))).status_code == 404
    both = await team["admin"].post(
        f"{team.base}/elevations",
        json={"document_id": doc["id"], "collection_id": doc["collection_id"], "reason": "x" * 20},
    )
    assert both.status_code == 422
    for role in ("manager", "member", "viewer"):
        assert (await elevate(team[role], team, doc["id"])).status_code == 403


async def test_elevation_on_a_collection_covers_its_documents(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    response = await team["admin"].post(
        f"{team.base}/elevations",
        json={"collection_id": doc["collection_id"], "reason": "Quarterly access audit"},
    )
    assert response.status_code == 201
    assert (await team["admin"].get(f"{team.base}/documents/{doc['id']}")).json()["access"][
        "readable"
    ] is True


async def test_expired_elevation_stops_working_and_is_audited_lazily_az07(
    world: World, superuser_engine: AsyncEngine
) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    admin = team["admin"]
    created = (await elevate(admin, team, doc["id"])).json()
    url = f"{team.base}/documents/{doc['id']}"
    assert (await admin.get(url)).json()["access"]["readable"] is True
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.access_elevations SET granted_at = now() - interval '3 hours', "
        "expires_at = now() - interval '1 hour' WHERE id = :i",
        i=created["id"],
    )
    # no job ran, yet the very next request cannot read
    assert (await admin.get(url)).json()["access"]["readable"] is False
    assert (await admin.get(f"{team.base}/elevations")).json() == []
    states = [
        e["state"]
        for e in (await admin.get(f"{team.base}/elevations", params={"state": "all"})).json()
    ]
    assert states == ["expired"]
    expired = await as_superuser(
        superuser_engine,
        "SELECT count(*) AS n FROM nexus.audit_events WHERE org_id = :o AND action = 'elevation.expired'",
        o=team.org_id,
    )
    assert expired[0].n == 1
    await admin.get(f"{team.base}/elevations")  # asking again does not record it twice
    again = await as_superuser(
        superuser_engine,
        "SELECT count(*) AS n FROM nexus.audit_events WHERE org_id = :o AND action = 'elevation.expired'",
        o=team.org_id,
    )
    assert again[0].n == 1


async def test_elevation_can_be_revoked_by_any_admin_or_the_grantee(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    first = (await elevate(team["admin"], team, doc["id"])).json()
    assert (
        await team["manager"].delete(f"{team.base}/elevations/{first['id']}")
    ).status_code == 404
    assert (await team.owner.delete(f"{team.base}/elevations/{first['id']}")).status_code == 204
    assert (await team["admin"].get(f"{team.base}/documents/{doc['id']}")).json()["access"][
        "readable"
    ] is False
    second = (await elevate(team["admin"], team, doc["id"])).json()
    assert (await team["admin"].delete(f"{team.base}/elevations/{second['id']}")).status_code == 204
    assert (
        await team["admin"].delete(f"{team.base}/elevations/{second['id']}")
    ).status_code == 204  # idempotent


async def test_explicit_deny_still_wins_over_elevation(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    await grant(
        team.owner, team.org_id, doc["id"], principal_id=team["admin"].user_id, effect="deny"
    )
    await elevate(team["admin"], team, doc["id"])
    assert (await team["admin"].get(f"{team.base}/documents/{doc['id']}")).json()["access"][
        "readable"
    ] is False


async def test_document_owners_see_elevations_on_their_documents(world: World) -> None:
    team = await make_team(world)
    col = await collection(team.owner, team.org_id)
    await team.owner.post(
        f"{team.base}/collections/{col['id']}/acl",
        json={
            "principal_type": "user",
            "principal_id": str(team["member"].user_id),
            "permission": "contribute",
        },
    )
    mine = await document(team["member"], team.org_id, col["id"], classification="restricted")
    await elevate(team["admin"], team, mine["id"])
    seen = (await team["member"].get(f"{team.base}/elevations")).json()
    assert [e["target_title"] for e in seen] == [mine["title"]]
    assert (await team["colleague"].get(f"{team.base}/elevations")).json() == []


async def test_access_review_lists_elevations_and_changes_to_my_own_access(world: World) -> None:
    team = await make_team(world)
    doc = await confidential(team)
    admin = team["admin"]
    await grant(team.owner, team.org_id, doc["id"], principal_id=admin.user_id, effect="deny")
    await grant(team.owner, team.org_id, doc["id"], principal_id=team["member"].user_id)
    await elevate(admin, team, doc["id"])
    review = await admin.get(f"{team.base}/access-review")
    assert review.status_code == 200
    body = review.json()
    assert [e["user_name"] for e in body["active_elevations"]] == [
        (await admin.get("/api/v1/me")).json()["display_name"]
    ]
    actions = [e["action"] for e in body["changes_affecting_you"]]
    assert actions.count("access_grant.created") == 1  # the deny aimed at me, not the member grant
    assert "elevation.granted" in actions
    assert (await team["member"].get(f"{team.base}/access-review")).status_code == 403

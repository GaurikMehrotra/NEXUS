"""Invitations: the token is shown once, stored only as a hash, single-use, expiring,
and bound to the invited email. Every failure path of accepting is exercised."""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app
from tests.conftest import make_settings
from tests.integration.harness import World, as_superuser, unique, world_for

ACCEPT = "/api/v1/invitations/accept"


def _key() -> dict[str, str]:
    return {"Idempotency-Key": unique("idem-")}


async def _expire(engine: AsyncEngine, invitation_id: str) -> None:
    await as_superuser(
        engine,
        "UPDATE nexus.invitations SET created_at = now() - interval '2 days', "
        "expires_at = now() - interval '1 second' WHERE id = :i",
        i=uuid.UUID(invitation_id),
    )


async def test_token_is_returned_once_and_only_its_hash_is_stored(
    world: World, superuser_engine: AsyncEngine
) -> None:
    owner = await world.actor()
    org_id = await owner.create_org()
    created = await owner.invite(org_id, "New.Person@Example.com", "manager")
    token = created["token"]
    assert created["email"] == "new.person@example.com"
    assert created["status"] == "pending"
    assert created["accept_url"].endswith(f"/invitations/accept#token={token}")
    rows = await as_superuser(
        superuser_engine,
        "SELECT token_hash FROM nexus.invitations WHERE id = :i",
        i=uuid.UUID(created["id"]),
    )
    assert bytes(rows[0].token_hash) == hashlib.sha256(token.encode()).digest()
    listed = (await owner.get(f"/api/v1/orgs/{org_id}/invitations")).json()["items"]
    assert [i["id"] for i in listed] == [created["id"]]
    assert "token" not in listed[0]


async def test_accept_creates_membership_once(world: World) -> None:
    owner, invitee = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    token = (await owner.invite(org_id, invitee.email, "viewer"))["token"]
    accepted = await invitee.post(ACCEPT, json={"token": token})
    assert accepted.status_code == 200
    assert accepted.json()["organization"]["role"] == "viewer"
    again = await invitee.post(ACCEPT, json={"token": token})
    assert again.status_code == 410
    assert again.json()["type"] == "nexus:errors/invitation-used"
    listed = await owner.get(f"/api/v1/orgs/{org_id}/invitations", params={"include_closed": True})
    assert listed.json()["items"][0]["status"] == "accepted"
    assert (await owner.get(f"/api/v1/orgs/{org_id}/invitations")).json()["items"] == []
    actions = [
        e["action"]
        for e in (await owner.get(f"/api/v1/orgs/{org_id}/audit-events")).json()["items"]
    ]
    assert actions[:2] == ["invitation.accepted", "invitation.created"]


async def test_accept_rejects_a_different_email(world: World) -> None:
    owner, intended, other = await world.actor(), await world.actor(), await world.actor()
    org_id = await owner.create_org()
    token = (await owner.invite(org_id, intended.email))["token"]
    response = await other.post(ACCEPT, json={"token": token})
    assert response.status_code == 403
    assert response.json()["type"] == "nexus:errors/invitation-email-mismatch"
    # The invitation is untouched and still works for the right person.
    assert (await intended.post(ACCEPT, json={"token": token})).status_code == 200


async def test_accept_requires_a_verified_email(world: World) -> None:
    owner = await world.actor()
    unverified = await world.actor(email_verified=False)
    org_id = await owner.create_org()
    token = (await owner.invite(org_id, unverified.email))["token"]
    response = await unverified.post(ACCEPT, json={"token": token})
    assert response.status_code == 403
    assert response.json()["type"] == "nexus:errors/email-not-verified"


async def test_expired_invitation(world: World, superuser_engine: AsyncEngine) -> None:
    owner, invitee = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    created = await owner.invite(org_id, invitee.email)
    await _expire(superuser_engine, created["id"])
    response = await invitee.post(ACCEPT, json={"token": created["token"]})
    assert response.status_code == 410
    assert response.json()["type"] == "nexus:errors/invitation-expired"
    listed = (await owner.get(f"/api/v1/orgs/{org_id}/invitations")).json()["items"]
    assert listed[0]["status"] == "expired"
    # An expired invitation does not block a fresh one; the old one is revoked.
    fresh = await owner.invite(org_id, invitee.email)
    assert (await invitee.post(ACCEPT, json={"token": fresh["token"]})).status_code == 200
    old = await invitee.post(ACCEPT, json={"token": created["token"]})
    assert old.status_code == 410


async def test_revoked_invitation(world: World) -> None:
    owner, invitee = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    created = await owner.invite(org_id, invitee.email)
    revoke = await owner.delete(f"/api/v1/orgs/{org_id}/invitations/{created['id']}")
    assert revoke.status_code == 204
    # Revoking twice is harmless.
    assert (
        await owner.delete(f"/api/v1/orgs/{org_id}/invitations/{created['id']}")
    ).status_code == 204
    response = await invitee.post(ACCEPT, json={"token": created["token"]})
    assert response.status_code == 410
    assert response.json()["type"] == "nexus:errors/invitation-revoked"
    events = (
        await owner.get(
            f"/api/v1/orgs/{org_id}/audit-events", params={"action": "invitation.revoked"}
        )
    ).json()["items"]
    assert len(events) == 1


async def test_accepted_invitation_cannot_be_revoked(world: World) -> None:
    owner, invitee = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    created = await owner.invite(org_id, invitee.email)
    await invitee.post(ACCEPT, json={"token": created["token"]})
    response = await owner.delete(f"/api/v1/orgs/{org_id}/invitations/{created['id']}")
    assert response.status_code == 409


async def test_unknown_and_malformed_tokens(world: World) -> None:
    alice = await world.actor()
    for token in ("A" * 43, "short", "x" * 44, "!" * 43, ""):
        response = await alice.post(ACCEPT, json={"token": token})
        assert response.status_code in (404, 422), token
        if response.status_code == 404:
            assert response.json()["type"] == "nexus:errors/invitation-not-found"


async def test_accept_when_already_a_member(world: World, superuser_engine: AsyncEngine) -> None:
    owner, member = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    await member.join(owner, org_id)
    # Arrange the edge case directly: an invitation for someone who joined meanwhile.
    second = await owner.post(
        f"/api/v1/orgs/{org_id}/invitations", json={"email": member.email}, headers=_key()
    )
    assert second.status_code == 409  # the API refuses to invite a member...
    assert second.json()["type"] == "nexus:errors/already-member"
    created = await owner.invite(org_id, unique("x") + "@example.com")
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.invitations SET email = :e WHERE id = :i",
        e=member.email,
        i=uuid.UUID(created["id"]),
    )
    response = await member.post(ACCEPT, json={"token": created["token"]})
    assert response.status_code == 409  # ...and accepting cannot duplicate a membership


async def test_duplicate_pending_invitation(world: World) -> None:
    owner = await world.actor()
    org_id = await owner.create_org()
    email = f"{unique()}@example.com"
    await owner.invite(org_id, email)
    response = await owner.post(
        f"/api/v1/orgs/{org_id}/invitations", json={"email": email.upper()}, headers=_key()
    )
    assert response.status_code == 409
    assert response.json()["type"] == "nexus:errors/invitation-pending"


async def test_invitation_validation(world: World) -> None:
    owner = await world.actor()
    org_id = await owner.create_org()
    url = f"/api/v1/orgs/{org_id}/invitations"
    for body in (
        {"email": "not-an-email"},
        {"email": "a@example.com", "role": "owner"},
        {"email": "a@example.com", "org_id": str(uuid.uuid4())},
        {"email": "a@example.com", "expires_at": "2099-01-01T00:00:00Z"},
    ):
        assert (await owner.post(url, json=body, headers=_key())).status_code == 422, body
    missing_dept = await owner.post(
        url, json={"email": "a@example.com", "department_id": str(uuid.uuid4())}, headers=_key()
    )
    assert missing_dept.status_code == 422


async def test_idempotency_key(world: World) -> None:
    owner = await world.actor()
    org_id = await owner.create_org()
    url = f"/api/v1/orgs/{org_id}/invitations"
    email = f"{unique()}@example.com"

    missing = await owner.post(url, json={"email": email})
    assert missing.status_code == 400
    assert missing.json()["type"] == "nexus:errors/idempotency-key-required"

    key = {"Idempotency-Key": unique("idem-")}
    first = await owner.post(url, json={"email": email}, headers=key)
    replay = await owner.post(url, json={"email": email}, headers=key)
    assert first.status_code == replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]
    assert first.json()["token"]
    assert replay.json()["token"] is None

    different = await owner.post(url, json={"email": f"{unique()}@example.com"}, headers=key)
    assert different.status_code == 422

    listed = (await owner.get(url)).json()["items"]
    assert len(listed) == 1


async def test_only_admins_manage_invitations(world: World) -> None:
    owner, manager = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    await manager.join(owner, org_id, "manager")
    created = await owner.invite(org_id, f"{unique()}@example.com")
    url = f"/api/v1/orgs/{org_id}/invitations"
    assert (await manager.get(url)).status_code == 403
    assert (
        await manager.post(url, json={"email": "z@example.com"}, headers=_key())
    ).status_code == 403
    assert (await manager.delete(f"{url}/{created['id']}")).status_code == 403


async def test_invitation_rate_limit() -> None:
    async for world in world_for(create_app(make_settings(invitations_per_org_per_hour=2))):
        owner = await world.actor()
        org_id = await owner.create_org()
        await owner.invite(org_id, f"{unique()}@example.com")
        await owner.invite(org_id, f"{unique()}@example.com")
        response = await owner.post(
            f"/api/v1/orgs/{org_id}/invitations",
            json={"email": f"{unique()}@example.com"},
            headers=_key(),
        )
        assert response.status_code == 429
        assert response.headers["retry-after"] == "3600"


async def test_invitation_list_pagination(world: World) -> None:
    owner = await world.actor()
    org_id = await owner.create_org()
    ids = {(await owner.invite(org_id, f"{unique()}@example.com"))["id"] for _ in range(3)}
    first = (await owner.get(f"/api/v1/orgs/{org_id}/invitations", params={"limit": 2})).json()
    second = (
        await owner.get(
            f"/api/v1/orgs/{org_id}/invitations",
            params={"limit": 2, "cursor": first["next_cursor"]},
        )
    ).json()
    assert {i["id"] for i in first["items"] + second["items"]} == ids
    assert second["next_cursor"] is None

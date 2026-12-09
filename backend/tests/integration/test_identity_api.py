"""Authentication over HTTP, user provisioning and the login audit trail."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app
from tests.conftest import client_for, make_settings
from tests.integration.harness import World, as_superuser, unique


async def test_first_request_provisions_the_user(
    world: World, superuser_engine: AsyncEngine
) -> None:
    actor = await world.actor("ada", name="Ada Lovelace")
    body = (await actor.get("/api/v1/me")).json()
    assert body == {
        "id": str(actor.user_id),
        "email": actor.email,
        "email_verified": True,
        "display_name": "Ada Lovelace",
        "avatar_url": None,
    }
    rows = await as_superuser(
        superuser_engine,
        "SELECT action FROM nexus.audit_events WHERE actor_user_id = :u ORDER BY id",
        u=actor.user_id,
    )
    assert [r.action for r in rows] == ["user.provisioned", "auth.login"]


async def test_login_is_audited_once_per_session(
    world: World, superuser_engine: AsyncEngine
) -> None:
    actor = await world.actor()
    for _ in range(3):
        assert (await actor.get("/api/v1/me")).status_code == 200
    # A new provider session (new token) is a new login.
    actor.token = world.signer.issue(actor.email)
    assert (await actor.get("/api/v1/me")).status_code == 200
    rows = await as_superuser(
        superuser_engine,
        "SELECT count(*) AS n FROM nexus.audit_events "
        "WHERE actor_user_id = :u AND action = 'auth.login'",
        u=actor.user_id,
    )
    assert rows[0].n == 2


async def test_roles_in_tokens_are_ignored(world: World) -> None:
    actor = await world.actor(
        role="owner", app_metadata={"role": "admin", "org_id": str(uuid.uuid4())}
    )
    body = (await actor.get("/api/v1/me/organizations")).json()
    assert body == []


async def test_profile_update(world: World) -> None:
    actor = await world.actor()
    response = await actor.patch(
        "/api/v1/me",
        json={"display_name": "Grace", "avatar_url": "https://example.com/g.png"},
    )
    assert response.status_code == 200
    assert response.json()["display_name"] == "Grace"
    assert (await actor.get("/api/v1/me")).json()["avatar_url"] == "https://example.com/g.png"


async def test_profile_update_validation(world: World) -> None:
    actor = await world.actor()
    for body in (
        {"avatar_url": "javascript:alert(1)"},
        {"avatar_url": "http://example.com/a.png"},
        {"display_name": ""},
        {"display_name": "x" * 121},
        {"email": "other@example.com"},  # not editable here; unknown fields are rejected
        {"id": str(uuid.uuid4())},
    ):
        assert (await actor.patch("/api/v1/me", json=body)).status_code == 422, body


async def test_missing_token_is_401_with_challenge(world: World) -> None:
    response = await world.client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer")
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_invalid_tokens_are_401(world: World) -> None:
    email = f"{unique()}@example.com"
    expired = world.signer.issue(email, ttl_seconds=-3600)
    for header in (
        "Basic dXNlcjpwYXNz",
        "Bearer",
        "Bearer not-a-jwt",
        f"Bearer {expired}",
        f"Bearer {world.signer.issue(email)}x",
    ):
        response = await world.client.get("/api/v1/me", headers={"Authorization": header})
        assert response.status_code == 401, header
        assert 'error="invalid_token"' in response.headers["www-authenticate"]
        assert "expired" not in response.text.lower()  # no oracle about why


async def test_unverified_email_can_sign_in_but_not_use_organizations(world: World) -> None:
    actor = await world.actor(email_verified=False)
    assert (await actor.get("/api/v1/me")).json()["email_verified"] is False
    response = await actor.post("/api/v1/orgs", json={"name": "X", "slug": unique("org-")})
    assert response.status_code == 403
    assert response.json()["type"] == "nexus:errors/email-not-verified"


async def test_same_email_with_a_different_subject_is_a_conflict(world: World) -> None:
    actor = await world.actor()
    impostor = world.signer.issue(actor.email, extra_claims={"sub": str(uuid.uuid4())})
    response = await world.client.get("/api/v1/me", headers={"Authorization": f"Bearer {impostor}"})
    assert response.status_code == 409
    assert response.json()["type"] == "nexus:errors/account-conflict"


async def test_provider_email_change_is_followed(world: World) -> None:
    actor = await world.actor()
    new_email = f"{unique('renamed')}@example.com"
    token = world.signer.issue(new_email, extra_claims={"sub": str(actor.user_id)})
    response = await world.client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["email"] == new_email


async def test_dev_token_endpoint(world: World) -> None:
    response = await world.client.post(
        "/api/v1/auth/dev/token", json={"email": f"{unique()}@example.com"}
    )
    assert response.status_code == 200
    token = response.json()["access_token"]
    me = await world.client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200


async def test_dev_token_endpoint_is_absent_outside_dev_auth() -> None:
    settings = make_settings(
        auth_mode="jwks",
        auth_issuer="https://issuer.example.com",
        auth_jwks_url="https://issuer.example.com/jwks.json",
    )
    async for client in client_for(create_app(settings)):
        response = await client.post("/api/v1/auth/dev/token", json={"email": "a@example.com"})
        assert response.status_code == 404
        paths = (await client.get("/api/v1/openapi.json")).json()["paths"]
        assert "/api/v1/auth/dev/token" not in paths

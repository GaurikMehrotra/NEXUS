"""Helpers for API integration tests: real app, real PostgreSQL, development tokens.

Each test creates its own users and organizations with unique emails and slugs,
so tests are independent without truncating tables between them.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.verification import DevSigner


def unique(prefix: str = "t") -> str:
    return f"{prefix}{uuid.uuid4().hex[:10]}"


@dataclass
class Actor:
    """A signed-in user talking to the API."""

    client: httpx.AsyncClient
    email: str
    token: str
    user_id: uuid.UUID
    memberships: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        headers = {**self.headers, **kwargs.pop("headers", {})}
        return await self.client.request(method, url, headers=headers, **kwargs)

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("POST", url, **kwargs)

    async def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("PATCH", url, **kwargs)

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("PUT", url, **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("DELETE", url, **kwargs)

    async def create_org(self, name: str = "Acme") -> uuid.UUID:
        response = await self.post("/api/v1/orgs", json={"name": name, "slug": unique("org-")})
        assert response.status_code == 201, response.text
        body = response.json()
        org_id = uuid.UUID(body["id"])
        self.memberships[org_id] = uuid.UUID(body["membership_id"])
        return org_id

    async def invite(self, org_id: uuid.UUID, email: str, role: str = "member") -> dict[str, Any]:
        response = await self.post(
            f"/api/v1/orgs/{org_id}/invitations",
            json={"email": email, "role": role},
            headers={"Idempotency-Key": unique("idem-")},
        )
        assert response.status_code == 201, response.text
        result: dict[str, Any] = response.json()
        return result

    async def join(self, inviter: Actor, org_id: uuid.UUID, role: str = "member") -> uuid.UUID:
        """Be invited by ``inviter`` and accept; returns the new membership ID."""
        invitation = await inviter.invite(org_id, self.email, role)
        response = await self.post(
            "/api/v1/invitations/accept", json={"token": invitation["token"]}
        )
        assert response.status_code == 200, response.text
        membership_id = uuid.UUID(response.json()["organization"]["membership_id"])
        self.memberships[org_id] = membership_id
        return membership_id


class World:
    """Creates actors against one running app."""

    def __init__(self, app: FastAPI, client: httpx.AsyncClient) -> None:
        self.app = app
        self.client = client

    @property
    def signer(self) -> DevSigner:
        signer = self.app.state.resources.auth
        assert isinstance(signer, DevSigner)
        return signer

    async def actor(
        self, prefix: str = "user", *, email_verified: bool = True, **claims: Any
    ) -> Actor:
        email = f"{unique(prefix)}@example.com"
        token = self.signer.issue(email, email_verified=email_verified, extra_claims=claims)
        actor = Actor(
            client=self.client,
            email=email,
            token=token,
            user_id=uuid.UUID(claims.get("sub", str(DevSigner.subject_for(email)))),
        )
        response = await actor.get("/api/v1/me")  # provisions the user
        assert response.status_code == 200, response.text
        return actor


async def as_superuser(engine: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    """Run SQL as the PostgreSQL superuser (bypasses RLS) to arrange or inspect state."""
    async with engine.begin() as connection:
        result = await connection.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


async def world_for(app: FastAPI) -> AsyncIterator[World]:
    from tests.conftest import client_for

    async for client in client_for(app):
        yield World(app, client)

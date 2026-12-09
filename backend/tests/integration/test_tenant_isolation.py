"""Tenant isolation.

* AZ-01: resources of an organization you do not belong to are indistinguishable
  from resources that do not exist (404), on every org-scoped endpoint, and
  resource IDs from another organization are 404 under your own organization.
* AZ-02: the tenant comes from the path and the server-side membership, never from
  request bodies or query parameters.
* AZ-20: the database enforces isolation on every tenant table even when the
  application issues unfiltered SQL (row-level security, forced).
* Privileges: ``audit_events`` is append-only for the application roles.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.engine import create_session_factory
from app.db.session import scoped_transaction
from tests.integration.harness import Actor, World, as_superuser, unique

TENANT_TABLES = (
    "organizations",
    "departments",
    "memberships",
    "groups",
    "group_members",
    "invitations",
    "audit_events",
)


@dataclass
class Tenant:
    owner: Actor
    member: Actor
    org_id: uuid.UUID
    membership_id: uuid.UUID
    department_id: str
    group_id: str
    invitation_id: str


async def _tenant(world: World) -> Tenant:
    owner, member = await world.actor(), await world.actor()
    org_id = await owner.create_org()
    membership_id = await member.join(owner, org_id)
    dept = (await owner.post(f"/api/v1/orgs/{org_id}/departments", json={"name": "D"})).json()
    group = (await owner.post(f"/api/v1/orgs/{org_id}/groups", json={"name": "G"})).json()
    await owner.put(f"/api/v1/orgs/{org_id}/groups/{group['id']}/members/{membership_id}")
    invitation = await owner.invite(org_id, f"{unique()}@example.com")
    return Tenant(owner, member, org_id, membership_id, dept["id"], group["id"], invitation["id"])


def _org_requests(org: uuid.UUID, t: Tenant) -> list[tuple[str, str, dict[str, object]]]:
    """Every org-scoped endpoint, addressed with ``org`` and ``t``'s resource IDs."""
    base = f"/api/v1/orgs/{org}"
    key = {"headers": {"Idempotency-Key": unique()}}
    return [
        ("GET", base, {}),
        ("PATCH", base, {"json": {"name": "Hijacked"}}),
        ("GET", f"{base}/members", {}),
        ("PATCH", f"{base}/members/{t.membership_id}", {"json": {"role": "viewer"}}),
        ("DELETE", f"{base}/members/{t.membership_id}", {}),
        ("GET", f"{base}/invitations", {}),
        ("POST", f"{base}/invitations", {"json": {"email": "spy@example.com"}, **key}),
        ("DELETE", f"{base}/invitations/{t.invitation_id}", {}),
        ("GET", f"{base}/departments", {}),
        ("POST", f"{base}/departments", {"json": {"name": "Spies"}}),
        ("PATCH", f"{base}/departments/{t.department_id}", {"json": {"name": "X"}}),
        ("DELETE", f"{base}/departments/{t.department_id}", {}),
        ("GET", f"{base}/groups", {}),
        ("POST", f"{base}/groups", {"json": {"name": "Spies"}}),
        ("PATCH", f"{base}/groups/{t.group_id}", {"json": {"name": "X"}}),
        ("DELETE", f"{base}/groups/{t.group_id}", {}),
        ("GET", f"{base}/groups/{t.group_id}/members", {}),
        ("PUT", f"{base}/groups/{t.group_id}/members/{t.membership_id}", {}),
        ("DELETE", f"{base}/groups/{t.group_id}/members/{t.membership_id}", {}),
        ("GET", f"{base}/audit-events", {}),
    ]


async def _snapshot(engine: AsyncEngine, org_id: uuid.UUID) -> tuple[object, ...]:
    rows = await as_superuser(
        engine,
        """
        SELECT o.name, o.acl_epoch,
          (SELECT count(*) FROM nexus.memberships WHERE org_id = :o),
          (SELECT string_agg(role::text || status::text, ',' ORDER BY id)
             FROM nexus.memberships WHERE org_id = :o),
          (SELECT string_agg(name, ',' ORDER BY id) FROM nexus.departments WHERE org_id = :o),
          (SELECT string_agg(name, ',' ORDER BY id) FROM nexus.groups WHERE org_id = :o),
          (SELECT count(*) FROM nexus.group_members WHERE org_id = :o),
          (SELECT count(*) FILTER (WHERE revoked_at IS NULL)
             FROM nexus.invitations WHERE org_id = :o)
        FROM nexus.organizations o WHERE o.id = :o
        """,
        o=org_id,
    )
    return tuple(rows[0])


async def test_az01_outsiders_get_404_everywhere_and_change_nothing(
    world: World, superuser_engine: AsyncEngine
) -> None:
    victim = await _tenant(world)
    outsider = await world.actor()
    await outsider.create_org()  # an admin elsewhere: no help here
    before = await _snapshot(superuser_engine, victim.org_id)
    for method, url, kwargs in _org_requests(victim.org_id, victim):
        response = await outsider.request(method, url, **kwargs)
        assert response.status_code == 404, (method, url, response.status_code)
        # Identical to a nonexistent organization: no existence oracle.
        assert response.json()["type"] == "nexus:errors/not-found", (method, url)
    assert await _snapshot(superuser_engine, victim.org_id) == before


async def test_az01_foreign_resource_ids_are_404_inside_your_own_org(
    world: World, superuser_engine: AsyncEngine
) -> None:
    victim, attacker = await _tenant(world), await _tenant(world)
    before = await _snapshot(superuser_engine, victim.org_id)
    # The attacker is the owner of their own organization but addresses the victim's
    # resource IDs through it.
    for method, url, kwargs in _org_requests(attacker.org_id, victim):
        if url.endswith(str(attacker.org_id)) or url.rsplit("/", 1)[-1] in (
            "members",
            "invitations",
            "departments",
            "groups",
            "audit-events",
        ):
            continue  # collection endpoints and the org itself are the attacker's own
        response = await attacker.owner.request(method, url, **kwargs)
        assert response.status_code == 404, (method, url, response.status_code)
    assert await _snapshot(superuser_engine, victim.org_id) == before


async def test_az01_nonexistent_org_looks_the_same(world: World) -> None:
    alice = await world.actor()
    response = await alice.get(f"/api/v1/orgs/{uuid.uuid4()}")
    assert response.status_code == 404
    assert response.json()["type"] == "nexus:errors/not-found"


async def test_az02_tenant_cannot_be_chosen_by_body_or_query(world: World) -> None:
    a, b = await _tenant(world), await _tenant(world)
    # Bodies that name another tenant are rejected outright (unknown fields).
    for url, body in (
        (f"/api/v1/orgs/{a.org_id}/departments", {"name": "X", "org_id": str(b.org_id)}),
        (f"/api/v1/orgs/{a.org_id}/groups", {"name": "X", "org_id": str(b.org_id)}),
        (
            f"/api/v1/orgs/{a.org_id}/members/{a.membership_id}",
            {"role": "viewer", "org_id": str(b.org_id)},
        ),
    ):
        method = "PATCH" if "/members/" in url else "POST"
        assert (await a.owner.request(method, url, json=body)).status_code == 422, url
    # Query parameters naming another tenant are ignored.
    listed = await a.owner.get(
        f"/api/v1/orgs/{a.org_id}/departments", params={"org_id": str(b.org_id)}
    )
    assert [d["id"] for d in listed.json()["items"]] == [a.department_id]
    # Token claims naming roles or organizations are ignored (only sub/email are trusted).
    forged = await world.actor(org_id=str(a.org_id), role="owner", app_metadata={"role": "owner"})
    assert (await forged.get(f"/api/v1/orgs/{a.org_id}")).status_code == 404


async def test_az20_rls_isolates_every_tenant_table(world: World, api_engine: AsyncEngine) -> None:
    a, b = await _tenant(world), await _tenant(world)
    sessions = create_session_factory(api_engine)
    for table in TENANT_TABLES:
        column = "id" if table == "organizations" else "org_id"
        # Deliberately unfiltered; table names come from a fixed tuple.
        query = text(f"SELECT DISTINCT {column} FROM nexus.{table}")  # noqa: S608
        async with scoped_transaction(sessions, user_id=a.owner.user_id, org_id=a.org_id) as s:
            seen = set((await s.execute(query)).scalars())
        if table == "organizations":
            # Your own memberships make your organizations visible (to list them).
            assert b.org_id not in seen, table
            assert a.org_id in seen, table
        else:
            assert seen == {a.org_id}, (table, seen)
        async with scoped_transaction(sessions) as s:  # no context: fail closed
            assert list((await s.execute(query)).scalars()) == [], table


async def test_az20_rls_blocks_cross_tenant_writes(world: World, api_engine: AsyncEngine) -> None:
    a, b = await _tenant(world), await _tenant(world)
    sessions = create_session_factory(api_engine)
    forged_writes: tuple[tuple[str, dict[str, object]], ...] = (
        ("INSERT INTO nexus.departments (id, org_id, name) VALUES (:id, :b, 'x')", {}),
        ("INSERT INTO nexus.groups (id, org_id, name) VALUES (:id, :b, 'x')", {}),
        (
            "INSERT INTO nexus.audit_events (org_id, actor_user_id, action) "
            "VALUES (:b, :user, 'forged.event')",
            {},
        ),
    )
    for sql, extra in forged_writes:
        params = {"id": uuid.uuid4(), "b": b.org_id, "user": a.owner.user_id, **extra}
        with pytest.raises(DBAPIError, match="row-level security"):
            async with scoped_transaction(sessions, user_id=a.owner.user_id, org_id=a.org_id) as s:
                await s.execute(text(sql), params)
    async with scoped_transaction(sessions, user_id=a.owner.user_id, org_id=a.org_id) as s:
        for table in ("departments", "groups", "memberships", "invitations"):
            updated = await s.execute(
                text(f"UPDATE nexus.{table} SET org_id = org_id WHERE org_id = :b"),  # noqa: S608
                {"b": b.org_id},
            )
            assert updated.rowcount == 0, table  # type: ignore[attr-defined]
    # Moving your own rows into another tenant violates the policies' WITH CHECK.
    with pytest.raises(DBAPIError, match="row-level security"):
        async with scoped_transaction(sessions, user_id=a.owner.user_id, org_id=a.org_id) as s:
            await s.execute(
                text("UPDATE nexus.departments SET org_id = :b WHERE org_id = :a"),
                {"a": a.org_id, "b": b.org_id},
            )


async def test_audit_events_are_append_only_for_the_app(
    world: World, api_engine: AsyncEngine
) -> None:
    a = await _tenant(world)
    sessions = create_session_factory(api_engine)
    for sql in (
        "UPDATE nexus.audit_events SET action = 'tampered'",
        "DELETE FROM nexus.audit_events",
        "TRUNCATE nexus.audit_events",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with scoped_transaction(sessions, user_id=a.owner.user_id, org_id=a.org_id) as s:
                await s.execute(text(sql))


async def test_rls_is_enabled_and_forced_on_every_nexus_table(
    superuser_engine: AsyncEngine,
) -> None:
    rows = await as_superuser(
        superuser_engine,
        """
        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'nexus' AND c.relkind = 'r' AND c.relname <> 'alembic_version'
        """,
    )
    assert {r.relname for r in rows} >= {
        *TENANT_TABLES,
        "users",
        "auth_sessions",
        "idempotency_keys",
    }
    unprotected = [r.relname for r in rows if not (r.relrowsecurity and r.relforcerowsecurity)]
    assert unprotected == []


async def test_users_and_organizations_cannot_be_deleted_by_the_app(
    api_engine: AsyncEngine,
) -> None:
    sessions = create_session_factory(api_engine)
    for table in ("users", "organizations"):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with scoped_transaction(sessions) as s:
                await s.execute(text(f"DELETE FROM nexus.{table}"))  # noqa: S608 - fixed names

"""Tenant isolation and non-disclosure on the Phase 3 endpoints (AZ-01, AZ-02, AZ-16, acl_epoch)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.docs_harness import collection, document, grant, pdf_bytes, upload
from tests.integration.harness import World, as_superuser


async def test_resources_of_another_organization_are_404_everywhere_az01(world: World) -> None:
    owner_a, outsider = await world.actor("a"), await world.actor("b")
    org_a, org_b = await owner_a.create_org(), await outsider.create_org()
    col = await collection(owner_a, org_a)
    doc = await document(owner_a, org_a, col["id"], classification="public")
    version_id = doc["latest_version"]["id"]
    elevation = (
        await owner_a.post(
            f"/api/v1/orgs/{org_a}/elevations",
            json={"document_id": doc["id"], "reason": "needed for an audit"},
        )
    ).json()
    paths = [
        ("GET", f"/collections/{col['id']}"),
        ("GET", f"/collections/{col['id']}/acl"),
        ("GET", f"/documents/{doc['id']}"),
        ("GET", f"/documents/{doc['id']}/versions"),
        ("GET", f"/documents/{doc['id']}/acl"),
        ("POST", f"/documents/{doc['id']}/versions/{version_id}/download"),
        ("POST", f"/documents/{doc['id']}/archive"),
        ("DELETE", f"/documents/{doc['id']}"),
        ("DELETE", f"/elevations/{elevation['id']}"),
    ]
    for method, path in paths:
        # B's own organization, A's resource ID: 404 (the resource is not in B's tenant)
        inside = await outsider.request(method, f"/api/v1/orgs/{org_b}{path}")
        assert inside.status_code == 404, (method, path, inside.text)
        # A's organization: B is not a member, indistinguishable from a missing organization
        across = await outsider.request(method, f"/api/v1/orgs/{org_a}{path}")
        assert across.status_code == 404, (method, path, across.text)
    for path in ("/documents", "/collections", "/elevations"):
        assert (await outsider.get(f"/api/v1/orgs/{org_a}{path}")).status_code == 404
    assert (await upload(outsider, org_a, col["id"])).status_code == 404
    # and B's tenant never lists A's documents
    assert (await outsider.get(f"/api/v1/orgs/{org_b}/documents")).json()["items"] == []


async def test_tenant_and_role_fields_in_bodies_are_rejected_not_honoured_az02(
    world: World,
) -> None:
    owner, outsider = await world.actor("a"), await world.actor("b")
    org_a, org_b = await owner.create_org(), await outsider.create_org()
    col = await collection(owner, org_a)
    doc = await document(owner, org_a, col["id"], classification="confidential")
    smuggled = await outsider.post(
        f"/api/v1/orgs/{org_b}/collections",
        json={"name": "x", "org_id": str(org_a), "role": "owner"},
    )
    assert smuggled.status_code == 422
    patch = await owner.patch(
        f"/api/v1/orgs/{org_a}/documents/{doc['id']}",
        json={"org_id": str(org_b), "owner_user_id": str(uuid.uuid4())},
    )
    assert patch.status_code == 422
    response = await outsider.post(
        f"/api/v1/orgs/{org_b}/documents",
        data={"collection_id": str(col["id"]), "org_id": str(org_a)},
        files={"file": ("a.pdf", pdf_bytes(), "application/pdf")},
    )
    assert response.status_code == 404  # org A's collection does not exist in org B
    queried = await outsider.get(f"/api/v1/orgs/{org_b}/documents", params={"org_id": str(org_a)})
    assert queried.json()["items"] == []


async def test_suspended_members_get_404_on_every_document_endpoint_az16(world: World) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    member = await world.actor("member")
    membership = await member.join(owner, org_id, "member")
    col = await collection(owner, org_id)
    doc = await document(owner, org_id, col["id"], classification="public")
    assert (await member.get(f"/api/v1/orgs/{org_id}/documents/{doc['id']}")).status_code == 200
    await owner.patch(f"/api/v1/orgs/{org_id}/members/{membership}", json={"status": "suspended"})
    for method, path in (
        ("GET", "/documents"),
        ("GET", f"/documents/{doc['id']}"),
        ("POST", f"/documents/{doc['id']}/versions/{doc['latest_version']['id']}/download"),
        ("GET", "/collections"),
        ("GET", "/elevations"),
    ):
        assert (await member.request(method, f"/api/v1/orgs/{org_id}{path}")).status_code == 404, (
            path
        )


async def test_unauthenticated_requests_are_rejected(world: World) -> None:
    org_id = uuid.uuid4()
    for method, path in (
        ("GET", f"/api/v1/orgs/{org_id}/documents"),
        ("POST", f"/api/v1/orgs/{org_id}/documents"),
        ("GET", f"/api/v1/orgs/{org_id}/collections"),
        ("POST", f"/api/v1/orgs/{org_id}/elevations"),
    ):
        assert (await world.client.request(method, path)).status_code == 401


async def test_permission_changes_bump_acl_epoch_in_the_same_transaction(
    world: World, superuser_engine: AsyncEngine
) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    member = await world.actor("member")
    await member.join(owner, org_id, "member")
    col = await collection(owner, org_id)
    doc = await document(owner, org_id, col["id"], classification="confidential")

    async def epoch() -> int:
        rows = await as_superuser(
            superuser_engine, "SELECT acl_epoch FROM nexus.organizations WHERE id = :o", o=org_id
        )
        return int(rows[0].acl_epoch)

    base = f"/api/v1/orgs/{org_id}"
    steps: dict[str, Callable[[], Awaitable[httpx.Response]]] = {
        "grant": lambda: grant(owner, org_id, doc["id"], principal_id=member.user_id),
        "reclassify": lambda: owner.patch(
            f"{base}/documents/{doc['id']}", json={"classification": "restricted"}
        ),
        "archive": lambda: owner.post(f"{base}/documents/{doc['id']}/archive"),
        "restore": lambda: owner.post(f"{base}/documents/{doc['id']}/restore"),
        "elevation": lambda: owner.post(
            f"{base}/elevations",
            json={"document_id": doc["id"], "reason": "scheduled access review"},
        ),
        "delete": lambda: owner.delete(f"{base}/documents/{doc['id']}"),
    }
    for name, step in steps.items():
        before = await epoch()
        response = await step()
        assert response.status_code < 300, (name, response.text)
        assert await epoch() > before, name


async def test_a_failed_permission_change_does_not_bump_acl_epoch(
    world: World, superuser_engine: AsyncEngine
) -> None:
    team_owner = await world.actor("owner")
    org_id = await team_owner.create_org()
    admin = await world.actor("admin")
    await admin.join(team_owner, org_id, "admin")
    doc = await document(
        team_owner,
        org_id,
        (await collection(team_owner, org_id))["id"],
        classification="confidential",
    )
    before = await as_superuser(
        superuser_engine, "SELECT acl_epoch FROM nexus.organizations WHERE id = :o", o=org_id
    )
    blocked = await grant(admin, org_id, doc["id"], principal_id=admin.user_id)
    assert blocked.status_code == 403
    after = await as_superuser(
        superuser_engine, "SELECT acl_epoch FROM nexus.organizations WHERE id = :o", o=org_id
    )
    assert after[0].acl_epoch == before[0].acl_epoch  # the whole transaction rolled back

"""Collections, uploads, versions, lifecycle and downloads (Phase 3)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app
from tests.conftest import make_settings
from tests.integration.docs_harness import (
    collection,
    document,
    docx_bytes,
    pdf_bytes,
    titles,
    upload,
)
from tests.integration.harness import Actor, World, as_superuser, unique, world_for


@pytest.fixture
async def org(world: World) -> tuple[Actor, uuid.UUID]:
    owner = await world.actor("owner")
    return owner, await owner.create_org()


# --- collections -------------------------------------------------------------------------


async def test_collection_crud_archive_restore_and_delete(org: tuple[Actor, uuid.UUID]) -> None:
    owner, org_id = org
    created = await collection(owner, org_id, "Policies", description="HR policies")
    assert created["can_manage"] and created["document_count"] == 0
    base = f"/api/v1/orgs/{org_id}/collections/{created['id']}"

    got = await owner.get(base)
    etag = got.headers["etag"]
    renamed = await owner.patch(base, json={"name": "Policies 2026"}, headers={"If-Match": etag})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Policies 2026"
    stale = await owner.patch(base, json={"name": "x"}, headers={"If-Match": etag})
    assert stale.status_code == 412

    assert (await owner.post(f"{base}/archive")).json()["archived"] is True
    listed = (await owner.get(f"/api/v1/orgs/{org_id}/collections")).json()["items"]
    assert created["id"] not in [c["id"] for c in listed]
    with_archived = await owner.get(
        f"/api/v1/orgs/{org_id}/collections", params={"include_archived": "true"}
    )
    assert created["id"] in [c["id"] for c in with_archived.json()["items"]]
    assert (await owner.post(f"{base}/restore")).json()["archived"] is False
    assert (await owner.delete(base)).status_code == 204
    assert (await owner.get(base)).status_code == 404


async def test_collection_names_are_unique_among_active_collections(
    org: tuple[Actor, uuid.UUID],
) -> None:
    owner, org_id = org
    first = await collection(owner, org_id, "Legal")
    duplicate = await owner.post(f"/api/v1/orgs/{org_id}/collections", json={"name": "legal"})
    assert duplicate.status_code == 409 and duplicate.json()["type"].endswith("name-taken")
    await owner.post(f"/api/v1/orgs/{org_id}/collections/{first['id']}/archive")
    assert (
        await owner.post(f"/api/v1/orgs/{org_id}/collections", json={"name": "Legal"})
    ).status_code == 201


async def test_non_empty_collection_cannot_be_deleted(org: tuple[Actor, uuid.UUID]) -> None:
    owner, org_id = org
    col = await collection(owner, org_id)
    await document(owner, org_id, col["id"])
    response = await owner.delete(f"/api/v1/orgs/{org_id}/collections/{col['id']}")
    assert response.status_code == 409 and response.json()["type"].endswith("collection-not-empty")


async def test_only_owners_admins_and_managers_create_collections(world: World) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    for role, expected in (("member", 403), ("viewer", 403), ("manager", 201), ("admin", 201)):
        person = await world.actor(role)
        await person.join(owner, org_id, role)
        response = await person.post(
            f"/api/v1/orgs/{org_id}/collections", json={"name": unique("c-")}
        )
        assert response.status_code == expected, role


async def test_creator_becomes_collection_manager(world: World) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    manager = await world.actor("manager")
    await manager.join(owner, org_id, "manager")
    mine = await collection(manager, org_id)
    theirs = await collection(owner, org_id)
    assert mine["can_manage"] is True and mine["can_contribute"] is True
    # Other collections are invisible to a manager who manages none of them (and sees no documents).
    assert (
        await manager.get(f"/api/v1/orgs/{org_id}/collections/{theirs['id']}")
    ).status_code == 404
    ids = [
        c["id"] for c in (await manager.get(f"/api/v1/orgs/{org_id}/collections")).json()["items"]
    ]
    assert ids == [mine["id"]]


# --- upload and validation ---------------------------------------------------------------


async def test_upload_creates_document_with_server_computed_metadata(
    org: tuple[Actor, uuid.UUID],
) -> None:
    import hashlib

    owner, org_id = org
    col = await collection(owner, org_id, default_classification="confidential")
    data = pdf_bytes()
    response = await upload(
        owner,
        org_id,
        col["id"],
        filename="../../Quarterly Report.pdf",
        data=data,
        tags="Finance, q3,finance",
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == "Quarterly Report"
    assert body["classification"] == "confidential"  # inherited from the collection default
    assert body["tags"] == ["finance", "q3"]
    version = body["latest_version"]
    assert version["original_filename"] == "Quarterly Report.pdf"  # path stripped
    assert version["detected_format"] == "pdf" and version["size_bytes"] == len(data)
    assert version["sha256"] == hashlib.sha256(data).hexdigest()
    assert version["processing_status"] == "queued" and body["current_version"] is None
    assert body["access"] == {"readable": True, "contributable": True, "manageable": True}


async def test_upload_queues_an_ingestion_job_in_the_same_transaction(
    org: tuple[Actor, uuid.UUID], superuser_engine: AsyncEngine
) -> None:
    owner, org_id = org
    doc = await document(owner, org_id, (await collection(owner, org_id))["id"])
    rows = await as_superuser(
        superuser_engine,
        "SELECT kind, status, payload FROM nexus.jobs WHERE org_id = :o",
        o=org_id,
    )
    assert [(r.kind, r.status) for r in rows] == [("ingest_version", "queued")]
    assert rows[0].payload["document_id"] == doc["id"]


@pytest.mark.parametrize(
    ("filename", "data", "status", "code"),
    [
        ("tool.exe", b"MZ\x90\x00", 415, "unsupported-format"),
        ("macro.docm", docx_bytes(), 415, "macro-enabled-format"),
        ("fake.pdf", docx_bytes(), 415, "format-mismatch"),
        ("old.doc", bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 64, 415, "legacy-office-format"),
        ("empty.pdf", b"", 422, "empty-file"),
    ],
)
async def test_hostile_uploads_are_rejected_and_nothing_is_stored(
    org: tuple[Actor, uuid.UUID],
    superuser_engine: AsyncEngine,
    filename: str,
    data: bytes,
    status: int,
    code: str,
) -> None:
    owner, org_id = org
    col = await collection(owner, org_id)
    response = await upload(owner, org_id, col["id"], filename=filename, data=data)
    assert response.status_code == status, response.text
    assert response.json()["type"].endswith(code)
    count = await as_superuser(
        superuser_engine, "SELECT count(*) AS n FROM nexus.documents WHERE org_id = :o", o=org_id
    )
    assert count[0].n == 0


async def test_oversized_upload_is_rejected_with_413() -> None:
    app = create_app(make_settings(max_upload_bytes=1024 * 1024))
    async for small in world_for(app):
        owner = await small.actor("owner")
        org_id = await owner.create_org()
        col = await collection(owner, org_id)
        response = await upload(
            owner, org_id, col["id"], data=b"%PDF-1.7\n" + b"x" * (1024 * 1024 + 512 * 1024)
        )
        assert response.status_code == 413
        assert response.json()["type"].endswith("file-too-large")
        # a file within the limit still works afterwards
        assert (await upload(owner, org_id, col["id"])).status_code == 201


async def test_duplicates_are_warned_about_and_can_be_overridden(
    org: tuple[Actor, uuid.UUID],
) -> None:
    owner, org_id = org
    col = await collection(owner, org_id)
    data = pdf_bytes()
    first = await upload(owner, org_id, col["id"], data=data, title="Original")
    again = await upload(owner, org_id, col["id"], data=data, title="Copy")
    assert again.status_code == 409
    problem = again.json()
    assert problem["type"].endswith("duplicate-document")
    assert [d["document_id"] for d in problem["duplicates"]] == [first.json()["id"]]
    forced = await upload(owner, org_id, col["id"], data=data, title="Copy", allow_duplicate="true")
    assert forced.status_code == 201


async def test_duplicate_warning_never_names_documents_the_uploader_cannot_see(
    world: World,
) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    member = await world.actor("member")
    await member.join(owner, org_id, "member")
    secret_collection = await collection(owner, org_id)
    shared = await collection(owner, org_id)
    data = pdf_bytes()
    await document(owner, org_id, secret_collection["id"], classification="restricted")  # unrelated
    await upload(owner, org_id, secret_collection["id"], data=data, classification="restricted")
    grant_response = await owner.post(
        f"/api/v1/orgs/{org_id}/collections/{shared['id']}/acl",
        json={
            "principal_type": "user",
            "principal_id": str(member.user_id),
            "permission": "contribute",
        },
    )
    assert grant_response.status_code == 201
    response = await upload(member, org_id, shared["id"], data=data)
    # The identical restricted document exists but is invisible to the member: no warning,
    # no hint that it exists.
    assert response.status_code == 201, response.text


async def test_uploading_requires_contribute_on_the_collection(world: World) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    col = await collection(owner, org_id)
    member = await world.actor("member")
    await member.join(owner, org_id, "member")
    viewer = await world.actor("viewer")
    await viewer.join(owner, org_id, "viewer")
    # Members hold no contribute by default; viewers never can; an unknown collection is 404.
    assert (await upload(member, org_id, col["id"])).status_code == 404
    assert (await upload(viewer, org_id, col["id"])).status_code == 404
    assert (await upload(owner, org_id, str(uuid.uuid4()))).status_code == 404
    archived = await collection(owner, org_id)
    await owner.post(f"/api/v1/orgs/{org_id}/collections/{archived['id']}/archive")
    assert (await upload(owner, org_id, archived["id"])).status_code in {403, 409}


# --- versions -----------------------------------------------------------------------------


async def test_new_versions_are_numbered_and_do_not_change_the_current_pointer(
    org: tuple[Actor, uuid.UUID], superuser_engine: AsyncEngine
) -> None:
    owner, org_id = org
    doc = await document(owner, org_id, (await collection(owner, org_id))["id"])
    base = f"/api/v1/orgs/{org_id}/documents/{doc['id']}"
    # Pretend ingestion finished for version 1 so there is a current version to protect.
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.document_versions SET processing_status = 'completed' WHERE document_id = :d",
        d=doc["id"],
    )
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.documents SET current_version_id = "
        "(SELECT id FROM nexus.document_versions WHERE document_id = :d) WHERE id = :d",
        d=doc["id"],
    )
    second = await owner.post(
        f"{base}/versions",
        files={"file": ("v2.docx", docx_bytes(), "application/octet-stream")},
    )
    assert second.status_code == 201, second.text
    assert second.json()["version_no"] == 2 and second.json()["is_current"] is False
    history = (await owner.get(f"{base}/versions")).json()
    assert [v["version_no"] for v in history] == [2, 1]
    current = (await owner.get(base)).json()
    assert current["current_version"]["version_no"] == 1  # AZ-13: still serving v1
    assert current["latest_version"]["version_no"] == 2


async def test_version_upload_requires_contribute(world: World) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    doc = await document(
        owner, org_id, (await collection(owner, org_id))["id"], classification="public"
    )
    reader = await world.actor("reader")
    await reader.join(owner, org_id, "member")
    response = await reader.post(
        f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions",
        files={"file": ("v2.pdf", pdf_bytes(), "application/pdf")},
    )
    assert response.status_code == 403  # can read it, cannot contribute


# --- listing, search, filters -------------------------------------------------------------------


async def test_listing_filters_sorting_and_cursor_pagination(org: tuple[Actor, uuid.UUID]) -> None:
    owner, org_id = org
    a = await collection(owner, org_id, "A")
    b = await collection(owner, org_id, "B")
    for name, col, tags, cls in (
        ("Charlie", a, "hr", "internal"),
        ("alpha", a, "hr,legal", "confidential"),
        ("Bravo", b, "legal", "internal"),
    ):
        await document(owner, org_id, col["id"], title=name, tags=tags, classification=cls)
    assert await titles(owner, org_id, sort="title", direction="asc") == [
        "alpha",
        "Bravo",
        "Charlie",
    ]
    assert await titles(owner, org_id, collection_id=a["id"], sort="title") == ["Charlie", "alpha"]
    assert sorted(await titles(owner, org_id, tag="legal")) == ["Bravo", "alpha"]
    assert await titles(owner, org_id, classification="confidential") == ["alpha"]
    assert await titles(owner, org_id, q="RAV") == ["Bravo"]
    assert await titles(owner, org_id, q="100%") == []  # wildcards are escaped
    assert await titles(owner, org_id, processing_status="queued") != []
    assert await titles(owner, org_id, processing_status="completed") == []

    seen: list[str] = []
    cursor = None
    for _ in range(5):
        page = (
            await owner.get(
                f"/api/v1/orgs/{org_id}/documents",
                params={
                    "limit": 2,
                    "sort": "title",
                    "direction": "asc",
                    **({"cursor": cursor} if cursor else {}),
                },
            )
        ).json()
        seen += [d["title"] for d in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == ["alpha", "Bravo", "Charlie"]
    bad = await owner.get(f"/api/v1/orgs/{org_id}/documents", params={"cursor": "garbage"})
    assert bad.status_code == 422


async def test_admins_see_unreadable_documents_as_managed_but_not_readable(world: World) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    admin = await world.actor("admin")
    await admin.join(owner, org_id, "admin")
    col = await collection(owner, org_id)
    secret = await document(
        owner, org_id, col["id"], title="Salary bands", classification="confidential"
    )
    listed = (await admin.get(f"/api/v1/orgs/{org_id}/documents")).json()["items"]
    assert [d["title"] for d in listed] == ["Salary bands"]
    assert listed[0]["access"] == {"readable": False, "contributable": False, "manageable": True}
    download = await admin.post(
        f"/api/v1/orgs/{org_id}/documents/{secret['id']}/versions/"
        f"{secret['latest_version']['id']}/download"
    )
    assert download.status_code == 403
    assert download.json()["type"].endswith("content-not-readable")  # AZ-05


async def test_members_cannot_find_confidential_documents_by_title_az03(world: World) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    member = await world.actor("member")
    await member.join(owner, org_id, "member")
    col = await collection(owner, org_id)
    await document(owner, org_id, col["id"], title="CEO salary band", classification="confidential")
    await document(owner, org_id, col["id"], title="Holiday calendar", classification="internal")
    assert await titles(member, org_id, q="salary") == []
    assert await titles(member, org_id) == ["Holiday calendar"]
    counts = {
        c["name"]: c["document_count"]
        for c in (await member.get(f"/api/v1/orgs/{org_id}/collections")).json()["items"]
    }
    assert counts[col["name"]] == 1  # the confidential document is not counted for the member
    owner_counts = (await owner.get(f"/api/v1/orgs/{org_id}/collections/{col['id']}")).json()
    assert owner_counts["document_count"] == 2


# --- lifecycle --------------------------------------------------------------------------------


async def test_document_update_archive_restore_and_move(org: tuple[Actor, uuid.UUID]) -> None:
    owner, org_id = org
    a, b = await collection(owner, org_id), await collection(owner, org_id)
    doc = await document(owner, org_id, a["id"], title="Draft")
    base = f"/api/v1/orgs/{org_id}/documents/{doc['id']}"
    etag = (await owner.get(base)).headers["etag"]
    updated = await owner.patch(
        base,
        json={
            "title": "Final",
            "tags": ["Ops", "ops"],
            "collection_id": b["id"],
            "classification": "internal",
        },
        headers={"If-Match": etag},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert (body["title"], body["tags"], body["collection_id"]) == ("Final", ["ops"], b["id"])
    assert (
        await owner.patch(base, json={"title": "x"}, headers={"If-Match": etag})
    ).status_code == 412
    assert (await owner.patch(base, json={"title": None})).status_code == 422
    assert (await owner.patch(base, json={"owner_user_id": str(uuid.uuid4())})).status_code == 422

    archived = await owner.post(f"{base}/archive")
    assert archived.json()["lifecycle_status"] == "archived"
    assert await titles(owner, org_id) == []
    assert await titles(owner, org_id, lifecycle="archived") == ["Final"]
    assert (await owner.patch(base, json={"title": "again"})).status_code == 409  # restore first
    assert (await owner.post(f"{base}/restore")).json()["lifecycle_status"] == "active"
    assert await titles(owner, org_id) == ["Final"]


async def test_permanent_delete_tombstones_and_queues_a_purge(
    org: tuple[Actor, uuid.UUID], superuser_engine: AsyncEngine
) -> None:
    owner, org_id = org
    doc = await document(owner, org_id, (await collection(owner, org_id))["id"])
    base = f"/api/v1/orgs/{org_id}/documents/{doc['id']}"
    assert (await owner.delete(base)).status_code == 202
    # A tombstoned document is gone for everyone, owner included (404, like a missing one).
    assert (await owner.delete(base)).status_code == 404
    assert (await owner.get(base)).status_code == 404
    assert await titles(owner, org_id) == []
    assert await titles(owner, org_id, lifecycle="archived") == []
    assert (
        await owner.get(f"/api/v1/orgs/{org_id}/documents", params={"lifecycle": "deleted"})
    ).status_code == 422
    jobs = await as_superuser(
        superuser_engine,
        "SELECT kind, priority FROM nexus.jobs WHERE org_id = :o AND kind = 'purge_document'",
        o=org_id,
    )
    assert len(jobs) == 1
    assert (await owner.post(f"{base}/restore")).status_code == 404


async def test_members_can_archive_their_own_documents_but_not_delete_them(world: World) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    member = await world.actor("member")
    await member.join(owner, org_id, "member")
    col = await collection(owner, org_id)
    await owner.post(
        f"/api/v1/orgs/{org_id}/collections/{col['id']}/acl",
        json={
            "principal_type": "user",
            "principal_id": str(member.user_id),
            "permission": "contribute",
        },
    )
    mine = await document(member, org_id, col["id"])
    base = f"/api/v1/orgs/{org_id}/documents/{mine['id']}"
    assert (await member.post(f"{base}/archive")).status_code == 200
    assert (await member.delete(base)).status_code == 403


# --- downloads ----------------------------------------------------------------------------------


async def test_download_returns_a_short_lived_signed_url_that_serves_the_file(
    org: tuple[Actor, uuid.UUID], superuser_engine: AsyncEngine
) -> None:
    owner, org_id = org
    data = pdf_bytes("download-me")
    doc = await document(owner, org_id, (await collection(owner, org_id))["id"], data=data)
    # Version 1 is not "current" until ingestion completes (Phase 4), but its uploader
    # and managers may fetch it.
    version_id = doc["latest_version"]["id"]
    response = await owner.post(
        f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions/{version_id}/download"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    async with httpx.AsyncClient() as plain:
        fetched = await plain.get(body["url"])
    assert fetched.status_code == 200 and fetched.content == data
    assert "attachment" in fetched.headers["content-disposition"]
    audit = await as_superuser(
        superuser_engine,
        "SELECT via_elevation FROM nexus.audit_events WHERE org_id = :o AND action = 'document.downloaded'",
        o=org_id,
    )
    assert [a.via_elevation for a in audit] == [False]


@pytest.fixture
async def short_lived_world() -> AsyncIterator[World]:
    async for w in world_for(create_app(make_settings(download_url_ttl_seconds=3))):
        yield w


async def test_signed_download_url_stops_working_after_expiry_az19(
    short_lived_world: World,
) -> None:
    owner = await short_lived_world.actor("owner")
    org_id = await owner.create_org()
    doc = await document(owner, org_id, (await collection(owner, org_id))["id"])
    url = (
        await owner.post(
            f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions/{doc['latest_version']['id']}/download"
        )
    ).json()["url"]
    async with httpx.AsyncClient() as plain:
        assert (await plain.get(url)).status_code == 200
        await asyncio.sleep(5)
        expired = await plain.get(url)
    assert expired.status_code == 403


async def test_signed_url_lifetime_is_capped_at_five_minutes() -> None:
    with pytest.raises(ValueError, match="download_url_ttl_seconds"):
        make_settings(download_url_ttl_seconds=301)


async def test_non_current_versions_are_limited_to_managers_and_uploaders(world: World) -> None:
    owner = await world.actor("owner")
    org_id = await owner.create_org()
    reader = await world.actor("reader")
    await reader.join(owner, org_id, "member")
    doc = await document(
        owner, org_id, (await collection(owner, org_id))["id"], classification="public"
    )
    version_id = doc["latest_version"]["id"]
    url = f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions/{version_id}/download"
    # Version 1 is not current (nothing is processed yet): readers cannot fetch it...
    assert (await reader.post(url)).status_code == 404
    # ...while the person who uploaded it can.
    assert (await owner.post(url)).status_code == 200

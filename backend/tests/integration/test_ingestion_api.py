"""Ingestion API: processing status, structure, reprocess, jobs admin, drain, lifespan worker."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app
from tests.conftest import TEST_WORKER_DB, make_settings
from tests.integration.docs_harness import collection, upload
from tests.integration.harness import Actor, World, as_superuser, world_for
from tests.integration.ingest_harness import (
    Pipeline,
    md_bytes,
    reset_jobs,
)
from tests.pdfgen import make_pdf

pytestmark = pytest.mark.integration

DRAIN_TOKEN = "drain-token-for-tests-0123456789"


async def uploaded(
    world: World, data: bytes, filename: str = "leave.md", classification: str = "internal"
) -> tuple[Actor, uuid.UUID, dict[str, Any]]:
    owner = await world.actor("ing-api")
    org_id = await owner.create_org()
    col = await collection(owner, org_id)
    response = await upload(
        owner, org_id, col["id"], filename=filename, data=data, classification=classification
    )
    assert response.status_code == 201, response.text
    return owner, org_id, response.json()


def base(org_id: uuid.UUID, doc: dict[str, Any]) -> str:
    return f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions/{doc['latest_version']['id']}"


async def test_processing_reports_stages_and_job(world: World, keyword_only: Pipeline) -> None:
    owner, org_id, doc = await uploaded(world, md_bytes())
    before = (await owner.get(f"{base(org_id, doc)}/processing")).json()
    assert before["status"] == "queued" and before["stages"] == []
    assert before["job"]["status"] == "queued"

    await keyword_only.drain()
    after = (await owner.get(f"{base(org_id, doc)}/processing")).json()
    assert after["status"] == "partially_processed"
    assert [s["stage"] for s in after["stages"]] == [
        "extract",
        "chunk",
        "embed",
        "index",
        "verify",
        "activate",
    ]
    assert after["job"]["status"] == "succeeded"


async def test_structure_is_paginated_with_parent_links(
    world: World, keyword_only: Pipeline
) -> None:
    owner, org_id, doc = await uploaded(world, md_bytes())
    await keyword_only.drain()
    url = f"{base(org_id, doc)}/structure"
    first = (await owner.get(url, params={"limit": 1})).json()
    assert len(first["items"]) == 1 and first["next_cursor"]
    seen = list(first["items"])
    cursor = first["next_cursor"]
    while cursor:
        page = (await owner.get(url, params={"limit": 1, "cursor": cursor})).json()
        seen += page["items"]
        cursor = page["next_cursor"]
    assert [c["ordinal"] for c in seen] == sorted(c["ordinal"] for c in seen)
    assert seen[0]["section_path"] == ["Leave policy"] and seen[0]["parent_ordinal"] is None
    assert (await owner.get(url, params={"cursor": "garbage"})).status_code == 422


async def test_processing_and_structure_respect_document_access(
    world: World, keyword_only: Pipeline
) -> None:
    owner, org_id, doc = await uploaded(world, md_bytes(), classification="confidential")
    await keyword_only.drain()
    member = await world.actor("ing-member")
    await member.join(owner, org_id, "member")
    stranger = await world.actor("ing-stranger")
    await stranger.create_org()
    for suffix in ("processing", "structure"):
        assert (await member.get(f"{base(org_id, doc)}/{suffix}")).status_code == 404
        assert (await stranger.get(f"{base(org_id, doc)}/{suffix}")).status_code == 404
    assert (await member.post(f"{base(org_id, doc)}/reprocess")).status_code == 404
    missing = f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions/{uuid.uuid4()}/processing"
    assert (await owner.get(missing)).status_code == 404


async def test_reprocess_requeues_and_rejects_in_flight_versions(
    world: World, keyword_only: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await uploaded(world, md_bytes())
    assert (await owner.post(f"{base(org_id, doc)}/reprocess")).status_code == 409  # still queued
    await keyword_only.drain()
    response = await owner.post(f"{base(org_id, doc)}/reprocess")
    assert response.status_code == 202 and response.json()["status"] == "queued"
    assert (await owner.get(f"{base(org_id, doc)}/processing")).json()["status"] == "queued"
    assert await keyword_only.drain() == 1
    assert (await owner.get(f"{base(org_id, doc)}/processing")).json()[
        "status"
    ] == "partially_processed"
    events = await as_superuser(
        superuser_engine,
        "SELECT count(*) AS n FROM nexus.audit_events WHERE action = 'document.reprocess_requested' "
        "AND org_id = :o",
        o=org_id,
    )
    assert events[0].n == 1


async def test_dead_jobs_are_listed_and_retried_by_admins_only(
    world: World, keyword_only: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await uploaded(world, make_pdf([[(12, "Hello world")]]), "scan.pdf")
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.document_versions SET processing_status = 'failed', error_code = 'processing_failed' "
        "WHERE id = :v",
        v=doc["latest_version"]["id"],
    )
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.jobs SET status = 'dead', attempts = 5, last_error = 'x' WHERE org_id = :o",
        o=org_id,
    )
    listed = (await owner.get(f"/api/v1/orgs/{org_id}/jobs", params={"status": "dead"})).json()[
        "items"
    ]
    assert len(listed) == 1 and listed[0]["status"] == "dead"
    job_id = listed[0]["id"]

    member = await world.actor("ing-plain")
    await member.join(owner, org_id, "member")
    assert (await member.get(f"/api/v1/orgs/{org_id}/jobs")).status_code == 403
    assert (await member.post(f"/api/v1/orgs/{org_id}/jobs/{job_id}/retry")).status_code == 403

    other = await world.actor("ing-other")
    other_org = await other.create_org()
    assert (await other.post(f"/api/v1/orgs/{other_org}/jobs/{job_id}/retry")).status_code == 404

    retried = await owner.post(f"/api/v1/orgs/{org_id}/jobs/{job_id}/retry")
    assert retried.status_code == 202 and retried.json()["status"] == "queued"
    assert retried.json()["attempts"] == 0
    assert (await owner.post(f"/api/v1/orgs/{org_id}/jobs/{job_id}/retry")).status_code == 409
    assert (await owner.get(f"{base(org_id, doc)}/processing")).json()["status"] == "queued"
    await keyword_only.drain()
    assert (await owner.get(f"{base(org_id, doc)}/processing")).json()[
        "status"
    ] == "partially_processed"


@pytest.fixture
async def drain_world(superuser_engine: AsyncEngine) -> AsyncIterator[World]:
    await reset_jobs(superuser_engine)
    settings = make_settings(worker_database_url=TEST_WORKER_DB, drain_token=DRAIN_TOKEN)
    async for w in world_for(create_app(settings)):
        yield w


@pytest.fixture
async def inprocess_world(superuser_engine: AsyncEngine) -> AsyncIterator[World]:
    await reset_jobs(superuser_engine)
    settings = make_settings(
        worker_database_url=TEST_WORKER_DB, worker_inprocess=True, worker_poll_interval_seconds=0.1
    )
    async for w in world_for(create_app(settings)):
        yield w


async def test_drain_endpoint_requires_the_token_and_runs_jobs(drain_world: World) -> None:
    world = drain_world
    owner, org_id, doc = await uploaded(world, md_bytes())
    url = "/api/v1/internal/jobs/drain"
    client = world.client
    assert (await client.post(url)).status_code == 404
    assert (await client.post(url, headers={"X-Drain-Token": "wrong"})).status_code == 404
    ok = await client.post(url, headers={"X-Drain-Token": DRAIN_TOKEN})
    assert ok.status_code == 200 and ok.json()["ran"] >= 1
    assert (await owner.get(f"{base(org_id, doc)}/processing")).json()[
        "status"
    ] == "partially_processed"


async def test_lifespan_runs_the_inprocess_worker(inprocess_world: World) -> None:
    world = inprocess_world
    assert world.app.state.worker_runtime is not None
    owner, org_id, doc = await uploaded(world, md_bytes())
    status = ""
    for _ in range(150):
        status = (await owner.get(f"{base(org_id, doc)}/processing")).json()["status"]
        if status == "partially_processed":
            break
        await asyncio.sleep(0.1)
    assert status == "partially_processed"


async def test_managers_who_cannot_read_see_status_but_not_content(
    world: World, keyword_only: Pipeline
) -> None:
    owner, org_id, doc = await uploaded(world, md_bytes())
    await keyword_only.drain()
    # Archived documents are managed but not readable (the same state admins are in).
    assert (
        await owner.post(f"/api/v1/orgs/{org_id}/documents/{doc['id']}/archive")
    ).status_code == 200
    assert (await owner.get(f"{base(org_id, doc)}/processing")).status_code == 200
    assert (await owner.get(f"{base(org_id, doc)}/structure")).status_code == 403

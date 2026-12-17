"""End-to-end pipeline tests against real PostgreSQL (with pgvector) and object storage."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.docs_harness import collection, upload
from tests.integration.harness import World, as_superuser
from tests.integration.ingest_harness import Pipeline, docx_content, md_bytes
from tests.pdfgen import make_pdf

pytestmark = pytest.mark.integration


async def upload_file(
    world: World, filename: str, data: bytes, mime: str = "application/octet-stream"
) -> tuple[Any, uuid.UUID, dict[str, Any]]:
    """An owner uploads one file into a fresh organization. Returns (actor, org_id, document)."""
    owner = await world.actor("ingest")
    org_id = await owner.create_org()
    col = await collection(owner, org_id)
    response = await upload(owner, org_id, col["id"], filename=filename, data=data)
    assert response.status_code == 201, response.text
    return owner, org_id, response.json()


async def sql(engine: AsyncEngine, query: str, **params: Any) -> list[Any]:
    return await as_superuser(engine, query, **params)


async def version_row(engine: AsyncEngine, version_id: str) -> Any:
    rows = await sql(
        engine,
        "SELECT processing_status::text AS status, error_code, embedding_model, page_count, "
        "extraction_meta, chunking_config, completed_at FROM nexus.document_versions WHERE id = :v",
        v=version_id,
    )
    return rows[0]


async def stages(engine: AsyncEngine, version_id: str) -> list[tuple[str, str]]:
    rows = await sql(
        engine,
        "SELECT stage, status FROM nexus.pipeline_stage_runs WHERE version_id = :v ORDER BY started_at",
        v=version_id,
    )
    return [(r.stage, r.status) for r in rows]


async def current_version(engine: AsyncEngine, document_id: str) -> str | None:
    rows = await sql(
        engine, "SELECT current_version_id FROM nexus.documents WHERE id = :d", d=document_id
    )
    return str(rows[0].current_version_id) if rows[0].current_version_id else None


# --- the happy paths ------------------------------------------------------------------


async def test_keyword_only_ingestion_ends_partially_processed_but_searchable(
    world: World, keyword_only: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await upload_file(world, "leave.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    assert doc["latest_version"]["processing_status"] == "queued"
    assert await keyword_only.drain() == 1

    row = await version_row(superuser_engine, version_id)
    assert row.status == "partially_processed" and row.embedding_model is None
    assert row.completed_at is not None and row.chunking_config["analyzer"] == "analyzer_v1"
    assert await stages(superuser_engine, version_id) == [
        ("extract", "succeeded"),
        ("chunk", "succeeded"),
        ("embed", "skipped"),
        ("index", "succeeded"),
        ("verify", "succeeded"),
        ("activate", "succeeded"),
    ]
    assert await current_version(superuser_engine, doc["id"]) == version_id

    chunks = await sql(
        superuser_engine,
        "SELECT kind::text, text, char_start, char_end, section_path, token_count "
        "FROM nexus.chunks WHERE version_id = :v ORDER BY ordinal",
        v=version_id,
    )
    assert chunks and chunks[0].section_path == ["Leave policy"] and chunks[0].kind == "section"
    assert {c.text for c in chunks} >= {chunks[0].text}
    assert any("Parental" in c.section_path for c in chunks)
    postings = await sql(
        superuser_engine,
        "SELECT count(*) AS n FROM nexus.chunk_terms WHERE version_id = :v AND term = 'leav'",
        v=version_id,
    )
    assert postings[0].n >= 1
    # Keyword-searchable versions are part of the authorized set; no vectors were stored.
    authorized = await sql(
        superuser_engine,
        "SELECT version_id FROM nexus.authorized_versions(:u, :o)",
        u=owner.user_id,
        o=org_id,
    )
    assert [str(r.version_id) for r in authorized] == [version_id]
    assert await keyword_only.points(version_id=version_id) == []


async def test_full_ingestion_with_embeddings_completes_and_indexes_vectors(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await upload_file(world, "leave.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    await pipeline.drain()
    row = await version_row(superuser_engine, version_id)
    assert row.status == "completed" and row.embedding_model == "test-hash-embedder-v1"
    chunk_count = (
        await sql(
            superuser_engine,
            "SELECT count(*) AS n FROM nexus.chunks WHERE version_id = :v",
            v=version_id,
        )
    )[0].n
    points = await pipeline.points(version_id=version_id)
    assert len(points) == chunk_count > 0
    for point in points:  # ADR-008: ids only, never text
        assert set(point.payload) == {"org_id", "document_id", "version_id"}
        assert point.payload["org_id"] == str(org_id) and point.payload["document_id"] == doc["id"]
    assert [s for _, s in await stages(superuser_engine, version_id)] == ["succeeded"] * 6


@pytest.mark.parametrize(
    ("filename", "data", "expected_text"),
    [
        ("handbook.docx", docx_content(), "Welcome to the company handbook."),
        (
            "page.html",
            b"<html><body><h1>Title</h1><p>HTML paragraph text.</p></body></html>",
            "HTML paragraph text.",
        ),
        ("data.csv", b"name,days\nAnnual,25\n", "name: Annual"),
        (
            "report.pdf",
            make_pdf([[(24, "Report"), (11, "PDF body text here.")]]),
            "PDF body text here.",
        ),
    ],
)
async def test_every_format_is_ingested(
    world: World,
    keyword_only: Pipeline,
    superuser_engine: AsyncEngine,
    filename: str,
    data: bytes,
    expected_text: str,
) -> None:
    _, _, doc = await upload_file(world, filename, data)
    version_id = doc["latest_version"]["id"]
    await keyword_only.drain()
    assert (await version_row(superuser_engine, version_id)).status == "partially_processed"
    texts = await sql(
        superuser_engine, "SELECT text FROM nexus.chunks WHERE version_id = :v", v=version_id
    )
    assert any(expected_text in t.text for t in texts)


async def test_pdf_pages_are_recorded_as_provenance(
    world: World, keyword_only: Pipeline, superuser_engine: AsyncEngine
) -> None:
    data = make_pdf(
        [[(24, "One"), (11, "first page text")], [(24, "Two"), (11, "second page text")]]
    )
    _, _, doc = await upload_file(world, "two.pdf", data)
    version_id = doc["latest_version"]["id"]
    await keyword_only.drain()
    assert (await version_row(superuser_engine, version_id)).page_count == 2
    pages = await sql(
        superuser_engine,
        "SELECT page_start, page_end FROM nexus.chunks WHERE version_id = :v ORDER BY ordinal",
        v=version_id,
    )
    assert {(p.page_start, p.page_end) for p in pages} == {(1, 1), (2, 2)}


# --- failures -------------------------------------------------------------------------


async def test_a_corrupt_file_fails_the_version_with_a_safe_code_and_succeeds_the_job(
    world: World, keyword_only: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await upload_file(
        world, "broken.pdf", b"%PDF-1.7\nthis is not really a pdf\n%%EOF\n"
    )
    version_id = doc["latest_version"]["id"]
    await keyword_only.drain()
    row = await version_row(superuser_engine, version_id)
    assert row.status == "failed" and row.error_code in {"pdf_unreadable", "no_text"}
    assert await current_version(superuser_engine, doc["id"]) is None
    job = (
        await sql(
            superuser_engine,
            "SELECT status::text AS s, last_error FROM nexus.jobs WHERE idempotency_key = :k",
            k=f"ingest:{version_id}",
        )
    )[0]
    assert job.s == "succeeded" and job.last_error is None
    states = dict(await stages(superuser_engine, version_id))
    assert states["extract"] == "failed"
    # The API reports the safe code, not content.
    versions = (await owner.get(f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions")).json()
    assert (
        versions[0]["processing_status"] == "failed" and versions[0]["error_code"] == row.error_code
    )


async def test_a_missing_stored_object_fails_permanently(
    world: World, keyword_only: Pipeline, superuser_engine: AsyncEngine
) -> None:
    _, _, doc = await upload_file(world, "gone.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    key = (
        await sql(
            superuser_engine,
            "SELECT storage_key FROM nexus.document_versions WHERE id = :v",
            v=version_id,
        )
    )[0].storage_key
    await world.app.state.resources.storage.delete(key)
    await keyword_only.drain()
    assert (await version_row(superuser_engine, version_id)).error_code == "object_missing"


# --- versioning (AZ-13) ---------------------------------------------------------------


async def test_new_version_replaces_the_served_one_only_when_complete(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await upload_file(
        world, "v1.md", md_bytes("Version one", "first body text")
    )
    v1 = doc["latest_version"]["id"]
    await pipeline.drain()
    assert await current_version(superuser_engine, doc["id"]) == v1

    response = await owner.post(
        f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions",
        files={"file": ("v2.md", md_bytes("Version two", "second body text"), "text/markdown")},
        data={"allow_duplicate": "false"},
    )
    assert response.status_code == 201, response.text
    v2 = response.json()["id"]
    # Queued but not processed: v1 is still the version served.
    assert await current_version(superuser_engine, doc["id"]) == v1

    await pipeline.drain()
    assert await current_version(superuser_engine, doc["id"]) == v2
    assert (await version_row(superuser_engine, v2)).status == "completed"
    # The superseded version is no longer retrievable: no chunks, postings or vectors remain.
    assert (
        await sql(
            superuser_engine, "SELECT count(*) AS n FROM nexus.chunks WHERE version_id = :v", v=v1
        )
    )[0].n == 0
    assert (
        await sql(
            superuser_engine,
            "SELECT count(*) AS n FROM nexus.chunk_terms WHERE version_id = :v",
            v=v1,
        )
    )[0].n == 0
    assert await pipeline.points(version_id=v1) == []
    assert await pipeline.points(version_id=v2) != []
    # ... but its file and history remain downloadable.
    assert (
        await sql(
            superuser_engine,
            "SELECT count(*) AS n FROM nexus.document_versions WHERE document_id = :d",
            d=doc["id"],
        )
    )[0].n == 2


async def test_a_failed_new_version_leaves_the_previous_one_serving(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await upload_file(world, "v1.md", md_bytes("Stable", "stable body text"))
    v1 = doc["latest_version"]["id"]
    await pipeline.drain()
    bad = await owner.post(
        f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions",
        files={"file": ("v2.pdf", b"%PDF-1.7\nnot a pdf\n%%EOF\n", "application/pdf")},
        data={"allow_duplicate": "false"},
    )
    assert bad.status_code == 201, bad.text
    v2 = bad.json()["id"]
    await pipeline.drain()
    assert (await version_row(superuser_engine, v2)).status == "failed"
    assert await current_version(superuser_engine, doc["id"]) == v1
    assert (
        await sql(
            superuser_engine, "SELECT count(*) AS n FROM nexus.chunks WHERE version_id = :v", v=v1
        )
    )[0].n > 0
    assert await pipeline.points(version_id=v1) != []


async def test_epoch_only_moves_when_retrievability_changes(
    world: World, keyword_only: Pipeline, superuser_engine: AsyncEngine
) -> None:
    _, org_id, doc = await upload_file(world, "e.md", md_bytes())
    before = (
        await sql(
            superuser_engine, "SELECT acl_epoch FROM nexus.organizations WHERE id = :o", o=org_id
        )
    )[0].acl_epoch
    await keyword_only.drain()
    after = (
        await sql(
            superuser_engine, "SELECT acl_epoch FROM nexus.organizations WHERE id = :o", o=org_id
        )
    )[0].acl_epoch
    # Five stage transitions did not bump the epoch each; activation bumps it (version becomes
    # retrievable and the current pointer moves).
    assert 1 <= after - before <= 3

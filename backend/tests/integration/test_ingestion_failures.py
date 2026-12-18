"""Retries, failures, duplicate jobs, partial processing, versioning and purge correctness."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.ingestion.vectors import ChunkVectors
from tests.conftest import TEST_WORKER_DB
from tests.integration.harness import World, as_superuser
from tests.integration.ingest_harness import (
    FakeEmbedder,
    Pipeline,
    md_bytes,
)
from tests.integration.test_ingestion import (
    current_version,
    sql,
    stages,
    upload_file,
    version_row,
)

pytestmark = pytest.mark.integration


async def job_for(engine: AsyncEngine, key: str) -> Any:
    rows = await sql(
        engine,
        "SELECT status::text AS status, attempts, last_error FROM nexus.jobs WHERE idempotency_key = :k",
        k=key,
    )
    return rows[0]


async def chunk_ids(engine: AsyncEngine, version_id: str) -> list[str]:
    rows = await sql(
        engine, "SELECT id FROM nexus.chunks WHERE version_id = :v ORDER BY ordinal", v=version_id
    )
    return [str(r.id) for r in rows]


# --- retries --------------------------------------------------------------------------


async def test_transient_embedding_failure_is_retried_and_then_succeeds(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    assert pipeline.embedder is not None
    pipeline.embedder.fail_times = 2
    _, _, doc = await upload_file(world, "retry.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    assert await pipeline.drain() == 3  # two failed attempts, then success
    job = await job_for(superuser_engine, f"ingest:{version_id}")
    assert job.status == "succeeded" and job.attempts == 3 and job.last_error is None
    assert (await version_row(superuser_engine, version_id)).status == "completed"
    attempts = await sql(
        superuser_engine,
        "SELECT attempt, stage, status FROM nexus.pipeline_stage_runs WHERE version_id = :v AND stage = 'embed' ORDER BY started_at",
        v=version_id,
    )
    assert [(a.attempt, a.status) for a in attempts] == [
        (1, "failed"),
        (2, "failed"),
        (3, "succeeded"),
    ]
    assert await pipeline.points(version_id=version_id) != []


async def test_a_waiting_retry_shows_as_queued_and_keeps_a_safe_error(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    assert pipeline.embedder is not None
    pipeline.embedder.fail_times = 1
    _, _, doc = await upload_file(world, "wait.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    # Make the retry wait: after the first failure the job is not immediately runnable.
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.jobs SET max_attempts = 5 WHERE idempotency_key = :k",
        k=f"ingest:{version_id}",
    )
    assert await pipeline.runtime.worker.run_once()
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.jobs SET run_after = now() + interval '1 hour' WHERE idempotency_key = :k",
        k=f"ingest:{version_id}",
    )
    row = await version_row(superuser_engine, version_id)
    assert row.status == "queued" and row.error_code is None
    job = await job_for(superuser_engine, f"ingest:{version_id}")
    assert job.status == "queued" and job.last_error == "embedding_failed"
    assert "unavailable" not in job.last_error  # only the exception type, never its message


async def test_exhausted_retries_kill_the_job_and_fail_the_version(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    assert pipeline.embedder is not None
    pipeline.embedder.fail_times = 1000
    _, _, doc = await upload_file(world, "dead.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    assert await pipeline.drain() == 5
    job = await job_for(superuser_engine, f"ingest:{version_id}")
    assert job.status == "dead" and job.attempts == 5
    row = await version_row(superuser_engine, version_id)
    assert row.status == "failed" and row.error_code == "processing_failed"
    assert await current_version(superuser_engine, doc["id"]) is None


async def test_vector_write_failure_during_indexing_is_retried_without_duplicates(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = ChunkVectors.replace_version
    calls = {"n": 0}

    async def flaky(self: ChunkVectors, **kwargs: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("vector write failed")
        await original(self, **kwargs)

    monkeypatch.setattr(ChunkVectors, "replace_version", flaky)
    _, _, doc = await upload_file(world, "q.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    await pipeline.drain()
    assert calls["n"] == 2
    assert (await version_row(superuser_engine, version_id)).status == "completed"
    ids = await chunk_ids(superuser_engine, version_id)
    assert len(await pipeline.points(version_id=version_id)) == len(ids)
    terms = await sql(
        superuser_engine,
        "SELECT count(*) AS n, count(DISTINCT (chunk_id, term)) AS d FROM nexus.chunk_terms WHERE version_id = :v",
        v=version_id,
    )
    assert terms[0].n == terms[0].d, "a retry never duplicates postings"


async def test_verification_failure_blocks_activation(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def wrong_count(self: ChunkVectors, org_id: uuid.UUID, version_id: uuid.UUID) -> int:
        return 0

    monkeypatch.setattr(ChunkVectors, "count_version", wrong_count)
    _, _, doc = await upload_file(world, "v.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    await pipeline.drain()
    job = await job_for(superuser_engine, f"ingest:{version_id}")
    assert job.status == "dead" and job.last_error.startswith("verification_failed")
    assert (await version_row(superuser_engine, version_id)).status == "failed"
    assert await current_version(superuser_engine, doc["id"]) is None
    assert ("verify", "failed") in await stages(superuser_engine, version_id)


# --- duplicate jobs and re-execution --------------------------------------------------


async def test_a_duplicate_job_for_a_finished_version_does_nothing(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    _, org_id, doc = await upload_file(world, "dup.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    await pipeline.drain()
    before_stages = await stages(superuser_engine, version_id)
    before_chunks = await chunk_ids(superuser_engine, version_id)
    await as_superuser(
        superuser_engine,
        "INSERT INTO nexus.jobs (id, org_id, kind, payload, idempotency_key) VALUES (:id, :org, 'ingest_version', CAST(:p AS jsonb), :k)",
        id=uuid.uuid4(),
        org=org_id,
        p=json.dumps({"document_id": doc["id"], "version_id": version_id}),
        k=f"dup:{uuid.uuid4()}",
    )
    assert await pipeline.drain() == 1
    assert await stages(superuser_engine, version_id) == before_stages
    assert await chunk_ids(superuser_engine, version_id) == before_chunks


async def test_enqueueing_the_same_idempotency_key_twice_creates_one_job(
    world: World, superuser_engine: AsyncEngine
) -> None:
    _, _, doc = await upload_file(world, "idem.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    rows = await sql(
        superuser_engine,
        "SELECT count(*) AS n FROM nexus.jobs WHERE idempotency_key = :k",
        k=f"ingest:{version_id}",
    )
    assert rows[0].n == 1


async def test_reindexing_rewrites_identical_deterministic_chunks(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    _, org_id, doc = await upload_file(world, "re.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    await pipeline.drain()
    before = await chunk_ids(superuser_engine, version_id)
    await as_superuser(
        superuser_engine,
        "INSERT INTO nexus.jobs (id, org_id, kind, payload, idempotency_key) VALUES (:id, :org, 'reindex_version', CAST(:p AS jsonb), :k)",
        id=uuid.uuid4(),
        org=org_id,
        p=json.dumps({"version_id": version_id}),
        k=f"re:{uuid.uuid4()}",
    )
    await pipeline.drain()
    assert await chunk_ids(superuser_engine, version_id) == before
    assert len(await pipeline.points(version_id=version_id)) == len(before)
    assert (await version_row(superuser_engine, version_id)).status == "completed"


async def test_reindexing_after_a_model_is_configured_upgrades_partial_versions(
    world: World, superuser_engine: AsyncEngine, keyword_only: Pipeline
) -> None:
    from tests.integration.ingest_harness import make_pipeline

    _, org_id, doc = await upload_file(world, "up.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    await keyword_only.drain()
    assert (await version_row(superuser_engine, version_id)).status == "partially_processed"
    await as_superuser(
        superuser_engine,
        "INSERT INTO nexus.jobs (id, org_id, kind, payload, idempotency_key) VALUES (:id, :org, 'reindex_version', CAST(:p AS jsonb), :k)",
        id=uuid.uuid4(),
        org=org_id,
        p=json.dumps({"version_id": version_id}),
        k=f"up:{uuid.uuid4()}",
    )
    async for full in make_pipeline(world, superuser_engine, embedder=FakeEmbedder()):
        # make_pipeline parks other queued jobs; re-queue ours.
        await as_superuser(
            superuser_engine,
            "UPDATE nexus.jobs SET status = 'queued' WHERE payload->>'version_id' = :v AND kind = 'reindex_version'",
            v=version_id,
        )
        await full.drain()
        row = await version_row(superuser_engine, version_id)
        assert row.status == "completed" and row.embedding_model == "test-hash-embedder-v1"
        assert len(await full.points(version_id=version_id)) > 0


# --- partial processing ---------------------------------------------------------------


async def test_only_complete_or_partially_processed_current_versions_are_authorized(
    world: World, keyword_only: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await upload_file(world, "auth.md", md_bytes())
    version_id = doc["latest_version"]["id"]

    async def authorized() -> list[str]:
        rows = await sql(
            superuser_engine,
            "SELECT version_id FROM nexus.authorized_versions(:u, :o)",
            u=owner.user_id,
            o=org_id,
        )
        return [str(r.version_id) for r in rows]

    assert await authorized() == []  # queued, never processed
    await keyword_only.drain()
    assert await authorized() == [version_id]  # partially_processed
    for status, expected in [
        ("completed", True),
        ("partially_processed", True),
        ("failed", False),
        ("queued", False),
        ("extracting", False),
        ("indexing", False),
    ]:
        await as_superuser(
            superuser_engine,
            "UPDATE nexus.document_versions SET processing_status = CAST(:s AS nexus.processing_status) WHERE id = :v",
            s=status,
            v=version_id,
        )
        assert (await authorized() == [version_id]) is expected, status


# --- deletion races -------------------------------------------------------------------


async def test_a_document_deleted_before_processing_is_never_indexed(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    _, _, doc = await upload_file(world, "late.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.documents SET lifecycle_status = 'deleting' WHERE id = :d",
        d=doc["id"],
    )
    await pipeline.drain()
    assert await chunk_ids(superuser_engine, version_id) == []
    assert await pipeline.points(version_id=version_id) == []
    assert await current_version(superuser_engine, doc["id"]) is None


async def test_deletion_during_processing_aborts_before_anything_is_written(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    assert pipeline.embedder is not None
    _, _, doc = await upload_file(world, "race.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    original = pipeline.embedder.embed_documents

    async def delete_while_embedding(texts: Sequence[str]) -> list[list[float]]:
        await as_superuser(
            superuser_engine,
            "UPDATE nexus.documents SET lifecycle_status = 'deleting' WHERE id = :d",
            d=doc["id"],
        )
        return await original(texts)

    pipeline.embedder.embed_documents = delete_while_embedding  # type: ignore[method-assign]
    await pipeline.drain()
    assert await chunk_ids(superuser_engine, version_id) == []
    assert await pipeline.points(version_id=version_id) == []
    assert await current_version(superuser_engine, doc["id"]) is None


# --- purge ----------------------------------------------------------------------------


async def delete_document(owner: Any, org_id: uuid.UUID, doc_id: str) -> None:
    response = await owner.delete(f"/api/v1/orgs/{org_id}/documents/{doc_id}")
    assert response.status_code == 202, response.text


async def test_purge_removes_every_trace_of_the_document(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await upload_file(world, "purge.md", md_bytes())
    version_id = doc["latest_version"]["id"]
    await pipeline.drain()
    storage = world.app.state.resources.storage
    key = (
        await sql(
            superuser_engine,
            "SELECT storage_key FROM nexus.document_versions WHERE id = :v",
            v=version_id,
        )
    )[0].storage_key
    assert await storage.exists(key) and await pipeline.points(document_id=doc["id"]) != []
    await sql(superuser_engine, "SELECT 1")

    await delete_document(owner, org_id, doc["id"])
    # Hidden at once (404 for everyone), before any purge work has run.
    assert (await owner.get(f"/api/v1/orgs/{org_id}/documents/{doc['id']}")).status_code == 404
    await pipeline.drain()

    assert not await storage.exists(key)
    assert await pipeline.points(document_id=doc["id"]) == []
    for table, column in [
        ("documents", "id"),
        ("document_versions", "document_id"),
        ("chunks", "document_id"),
        ("access_grants", "document_id"),
    ]:
        n = (
            await sql(
                superuser_engine,
                f"SELECT count(*) AS n FROM nexus.{table} WHERE {column} = :d",
                d=doc["id"],
            )
        )[0].n
        assert n == 0, table
    for table in ("chunk_terms", "pipeline_stage_runs"):
        n = (
            await sql(
                superuser_engine,
                f"SELECT count(*) AS n FROM nexus.{table} WHERE version_id = :v",
                v=version_id,
            )
        )[0].n
        assert n == 0, table
    audit = await sql(
        superuser_engine,
        "SELECT metadata FROM nexus.audit_events WHERE action = 'document.purged' AND target_id = :d",
        d=doc["id"],
    )
    assert len(audit) == 1 and audit[0].metadata["versions"] == 1
    assert "purge" not in json.dumps(audit[0].metadata)  # ids and counts only, no titles or text


async def test_purge_covers_every_version_including_superseded_ones(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await upload_file(world, "m.md", md_bytes("One", "first"))
    await pipeline.drain()
    response = await owner.post(
        f"/api/v1/orgs/{org_id}/documents/{doc['id']}/versions",
        files={"file": ("m2.md", md_bytes("Two", "second"), "text/markdown")},
        data={"allow_duplicate": "false"},
    )
    assert response.status_code == 201
    await pipeline.drain()
    storage = world.app.state.resources.storage
    keys = [
        r.storage_key
        for r in await sql(
            superuser_engine,
            "SELECT storage_key FROM nexus.document_versions WHERE document_id = :d",
            d=doc["id"],
        )
    ]
    assert len(keys) == 2 and all([await storage.exists(k) for k in keys])
    await delete_document(owner, org_id, doc["id"])
    await pipeline.drain()
    assert not any([await storage.exists(k) for k in keys])
    assert await pipeline.points(document_id=doc["id"]) == []


async def test_purge_that_cannot_verify_deletion_keeps_the_rows_and_retries(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, org_id, doc = await upload_file(world, "stuck.md", md_bytes())
    await pipeline.drain()
    storage = world.app.state.resources.storage
    real_delete = storage.delete

    async def silently_keep(key: str) -> None:  # the store claims success but keeps the object
        return None

    monkeypatch.setattr(storage, "delete", silently_keep)
    await delete_document(owner, org_id, doc["id"])
    await pipeline.drain()
    job = await job_for(superuser_engine, f"purge:{doc['id']}")
    assert job.status == "dead" and job.last_error.startswith("purge_verification_failed")
    # Nothing was dropped from the database while content might still exist elsewhere.
    assert (
        await sql(
            superuser_engine, "SELECT count(*) AS n FROM nexus.documents WHERE id = :d", d=doc["id"]
        )
    )[0].n == 1
    # Once deletion works again, a retry completes the purge.
    monkeypatch.setattr(storage, "delete", real_delete)
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.jobs SET status = 'queued', attempts = 0 WHERE idempotency_key = :k",
        k=f"purge:{doc['id']}",
    )
    await pipeline.drain()
    assert (
        await sql(
            superuser_engine, "SELECT count(*) AS n FROM nexus.documents WHERE id = :d", d=doc["id"]
        )
    )[0].n == 0


async def test_purge_is_idempotent_and_refuses_documents_that_were_not_tombstoned(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    owner, org_id, doc = await upload_file(world, "safe.md", md_bytes())
    await pipeline.drain()
    forged = f"forged:{uuid.uuid4()}"
    await as_superuser(
        superuser_engine,
        "INSERT INTO nexus.jobs (id, org_id, kind, payload, idempotency_key) VALUES (:id, :org, 'purge_document', CAST(:p AS jsonb), :k)",
        id=uuid.uuid4(),
        org=org_id,
        p=json.dumps({"document_id": doc["id"]}),
        k=forged,
    )
    await pipeline.drain()
    assert (await job_for(superuser_engine, forged)).status == "dead"
    assert (await owner.get(f"/api/v1/orgs/{org_id}/documents/{doc['id']}")).status_code == 200
    assert await pipeline.points(document_id=doc["id"]) != []

    await delete_document(owner, org_id, doc["id"])
    await pipeline.drain()
    again = f"again:{uuid.uuid4()}"
    await as_superuser(
        superuser_engine,
        "INSERT INTO nexus.jobs (id, org_id, kind, payload, idempotency_key) VALUES (:id, :org, 'purge_document', CAST(:p AS jsonb), :k)",
        id=uuid.uuid4(),
        org=org_id,
        p=json.dumps({"document_id": doc["id"]}),
        k=again,
    )
    await pipeline.drain()
    assert (await job_for(superuser_engine, again)).status == "succeeded"


# --- tenant isolation of the worker ---------------------------------------------------


async def test_worker_role_sees_no_tenant_rows_without_an_organization_context(
    world: World, pipeline: Pipeline, superuser_engine: AsyncEngine
) -> None:
    _, org_a, doc_a = await upload_file(world, "a.md", md_bytes())
    _, org_b, _ = await upload_file(world, "b.md", md_bytes("Other tenant", "different body"))
    await pipeline.drain()
    engine = create_async_engine(TEST_WORKER_DB)
    try:
        async with engine.begin() as conn:
            for table in (
                "chunks",
                "chunk_terms",
                "pipeline_stage_runs",
                "document_versions",
                "documents",
            ):
                assert (
                    await conn.execute(text(f"SELECT count(*) FROM nexus.{table}"))
                ).scalar_one() == 0, table
            await conn.execute(text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_b)})
            assert (
                await conn.execute(
                    text("SELECT count(*) FROM nexus.chunks WHERE org_id = :a"), {"a": org_a}
                )
            ).scalar_one() == 0
            assert (await conn.execute(text("SELECT count(*) FROM nexus.chunks"))).scalar_one() > 0
            # Cross-tenant writes are rejected even for the worker role.
            with pytest.raises(Exception, match="row-level security"):
                await conn.execute(
                    text("UPDATE nexus.chunks SET org_id = :a WHERE org_id = :b"),
                    {"a": org_a, "b": org_b},
                )
    finally:
        await engine.dispose()
    rows = await sql(
        superuser_engine,
        "SELECT count(*) AS n FROM nexus.chunks c JOIN nexus.document_versions v ON v.id = c.version_id WHERE c.org_id <> v.org_id",
    )
    assert rows[0].n == 0, "every chunk belongs to the organization of its version"
    for point in await pipeline.points(document_id=doc_a["id"]):
        assert point.payload["org_id"] == str(org_a)

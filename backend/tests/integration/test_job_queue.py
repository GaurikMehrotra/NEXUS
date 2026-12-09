"""The PostgreSQL job queue (ADR-005): claiming, leases, retries, dead letters, idempotency."""

from __future__ import annotations

import asyncio
import json
import random
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.db.engine import create_session_factory
from app.jobs.queue import JobQueue, backoff_seconds
from app.jobs.worker import JobContext, JobError, Worker
from tests.conftest import TEST_WORKER_DB
from tests.integration.harness import as_superuser
from tests.integration.ingest_harness import reset_jobs

pytestmark = pytest.mark.integration


@pytest.fixture
async def worker_engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(TEST_WORKER_DB, pool_size=10, max_overflow=10)
    yield engine
    await engine.dispose()


@pytest.fixture
async def queue(worker_engine: AsyncEngine, superuser_engine: AsyncEngine) -> JobQueue:
    await reset_jobs(superuser_engine)
    return JobQueue(
        create_session_factory(worker_engine), retry_base_seconds=0, retry_max_seconds=0
    )


async def add_job(engine: AsyncEngine, kind: str = "test", **columns: Any) -> uuid.UUID:
    job_id = uuid.uuid4()
    values = {"id": job_id, "kind": kind, "payload": json.dumps({}), **columns}
    names = ", ".join(values)
    binds = ", ".join(f"CAST(:{k} AS jsonb)" if k == "payload" else f":{k}" for k in values)
    await as_superuser(engine, f"INSERT INTO nexus.jobs ({names}) VALUES ({binds})", **values)
    return job_id


async def job(engine: AsyncEngine, job_id: uuid.UUID) -> Any:
    return (
        await as_superuser(
            engine,
            "SELECT status::text AS status, attempts, lease_owner, last_error, run_after > now() AS delayed "
            "FROM nexus.jobs WHERE id = :id",
            id=job_id,
        )
    )[0]


def test_backoff_grows_exponentially_with_jitter_and_a_cap() -> None:
    rng = random.Random(1)
    delays = [backoff_seconds(n, base=5, cap=100, rng=rng) for n in range(1, 8)]
    for attempt, delay in enumerate(delays, start=1):
        nominal = min(100, 5 * 2 ** (attempt - 1))
        assert nominal * 0.5 <= delay <= nominal
    assert max(delays) <= 100 and delays[3] > delays[0]


async def test_claim_complete_cycle(queue: JobQueue, superuser_engine: AsyncEngine) -> None:
    job_id = await add_job(superuser_engine)
    claimed = await queue.claim("w1", lease_seconds=60)
    assert claimed is not None and claimed.id == job_id and claimed.attempts == 1
    assert (await job(superuser_engine, job_id)).status == "running"
    assert await queue.claim("w2", lease_seconds=60) is None, "a leased job is not claimable"
    assert await queue.complete(job_id, "w1")
    assert (await job(superuser_engine, job_id)).status == "succeeded"


async def test_priority_then_age_order(queue: JobQueue, superuser_engine: AsyncEngine) -> None:
    low = await add_job(superuser_engine, priority=100)
    high = await add_job(superuser_engine, priority=10)
    first = await queue.claim("w", lease_seconds=60)
    second = await queue.claim("w", lease_seconds=60)
    assert first and second and (first.id, second.id) == (high, low)


async def test_future_run_after_is_not_claimable(
    queue: JobQueue, superuser_engine: AsyncEngine
) -> None:
    await add_job(superuser_engine, run_after=datetime(2999, 1, 1, tzinfo=UTC))
    assert await queue.claim("w", lease_seconds=60) is None


async def test_only_the_lease_owner_may_complete_fail_or_heartbeat(
    queue: JobQueue, superuser_engine: AsyncEngine
) -> None:
    job_id = await add_job(superuser_engine)
    claimed = await queue.claim("owner", lease_seconds=60)
    assert claimed
    assert not await queue.complete(job_id, "intruder")
    assert not await queue.heartbeat(job_id, "intruder", lease_seconds=60)
    assert await queue.fail(claimed, "intruder", code="x", message="y") is None
    assert (await job(superuser_engine, job_id)).status == "running"


async def test_failure_requeues_with_backoff_then_dies_after_max_attempts(
    queue: JobQueue, superuser_engine: AsyncEngine
) -> None:
    job_id = await add_job(superuser_engine, max_attempts=3)
    for attempt in (1, 2):
        claimed = await queue.claim("w", lease_seconds=60)
        assert claimed and claimed.attempts == attempt
        assert await queue.fail(claimed, "w", code="boom", message="transient") == "queued"
        row = await job(superuser_engine, job_id)
        assert row.status == "queued" and row.last_error == "boom: transient"
    claimed = await queue.claim("w", lease_seconds=60)
    assert claimed and claimed.attempts == 3
    assert await queue.fail(claimed, "w", code="boom", message="still failing") == "dead"
    assert (await job(superuser_engine, job_id)).status == "dead"
    assert await queue.claim("w", lease_seconds=60) is None, "dead jobs are never claimed"


async def test_backoff_delays_the_next_attempt(
    worker_engine: AsyncEngine, superuser_engine: AsyncEngine
) -> None:
    await reset_jobs(superuser_engine)
    queue = JobQueue(
        create_session_factory(worker_engine), retry_base_seconds=600, retry_max_seconds=600
    )
    job_id = await add_job(superuser_engine)
    claimed = await queue.claim("w", lease_seconds=60)
    assert claimed and await queue.fail(claimed, "w", code="x", message="y") == "queued"
    assert (await job(superuser_engine, job_id)).delayed
    assert await queue.claim("w", lease_seconds=60) is None


async def test_a_non_retryable_failure_is_dead_immediately(
    queue: JobQueue, superuser_engine: AsyncEngine
) -> None:
    job_id = await add_job(superuser_engine)
    claimed = await queue.claim("w", lease_seconds=60)
    assert claimed
    assert (
        await queue.fail(claimed, "w", code="bad_payload", message="x", retryable=False) == "dead"
    )
    assert (await job(superuser_engine, job_id)).status == "dead"


async def test_expired_lease_is_recovered_by_another_worker(
    queue: JobQueue, superuser_engine: AsyncEngine
) -> None:
    job_id = await add_job(superuser_engine)
    assert await queue.claim("crashed", lease_seconds=60)
    await as_superuser(
        superuser_engine,
        "UPDATE nexus.jobs SET lease_expires_at = now() - interval '1 second' WHERE id = :id",
        id=job_id,
    )
    recovered = await queue.claim("rescuer", lease_seconds=60)
    assert recovered and recovered.id == job_id and recovered.attempts == 2
    # The crashed worker lost its lease: it can no longer complete or fail the job.
    assert not await queue.complete(job_id, "crashed")
    assert await queue.complete(job_id, "rescuer")


async def test_heartbeat_extends_the_lease(queue: JobQueue, superuser_engine: AsyncEngine) -> None:
    job_id = await add_job(superuser_engine)
    await queue.claim("w", lease_seconds=1)
    assert await queue.heartbeat(job_id, "w", lease_seconds=300)
    await asyncio.sleep(1.2)
    assert await queue.claim("other", lease_seconds=60) is None, "a renewed lease is respected"


async def test_a_job_that_keeps_killing_its_worker_ends_dead(
    queue: JobQueue, superuser_engine: AsyncEngine
) -> None:
    job_id = await add_job(superuser_engine, max_attempts=2)
    for _ in range(2):
        assert await queue.claim("w", lease_seconds=60)
        await as_superuser(
            superuser_engine,
            "UPDATE nexus.jobs SET lease_expires_at = now() - interval '1 second' WHERE id = :id",
            id=job_id,
        )
    assert await queue.claim("w", lease_seconds=60) is None
    row = await job(superuser_engine, job_id)
    assert row.status == "dead" and row.last_error.startswith("lease_expired")


async def test_enqueue_is_idempotent_and_transactional(
    superuser_engine: AsyncEngine, world: Any
) -> None:
    from sqlalchemy import select

    from app.db.models import Job
    from app.db.session import scoped_transaction
    from app.jobs.queue import enqueue

    owner = await world.actor("queue")
    org_id = await owner.create_org()
    sessions = world.app.state.resources.sessions
    key = f"test:{uuid.uuid4()}"
    for _ in range(3):
        async with scoped_transaction(sessions, org_id=org_id) as session:
            await enqueue(
                session, org_id=org_id, kind="test", payload={"a": 1}, idempotency_key=key
            )
    async with scoped_transaction(sessions, org_id=org_id) as session:
        assert (
            len((await session.execute(select(Job.id).where(Job.idempotency_key == key))).all())
            == 1
        )
    # A rolled-back transaction leaves no job behind.
    rolled = f"test:{uuid.uuid4()}"
    with pytest.raises(RuntimeError):
        async with scoped_transaction(sessions, org_id=org_id) as session:
            await enqueue(session, org_id=org_id, kind="test", payload={}, idempotency_key=rolled)
            raise RuntimeError("abort")
    async with scoped_transaction(sessions, org_id=org_id) as session:
        assert (
            await session.execute(select(Job.id).where(Job.idempotency_key == rolled))
        ).first() is None


async def test_concurrent_workers_never_process_a_job_twice(
    worker_engine: AsyncEngine, superuser_engine: AsyncEngine
) -> None:
    await reset_jobs(superuser_engine)
    ids = [
        await add_job(superuser_engine, kind="count", payload=json.dumps({"n": i}))
        for i in range(40)
    ]
    seen: list[uuid.UUID] = []

    async def handler(ctx: JobContext) -> None:
        seen.append(ctx.job.id)
        await asyncio.sleep(random.random() * 0.01)

    sessions = create_session_factory(worker_engine)
    workers = [
        Worker(
            JobQueue(sessions), sessions, {"count": handler}, worker_id=f"w{i}", poll_interval=0.01
        )
        for i in range(6)
    ]
    ran = await asyncio.gather(*(w.drain(100) for w in workers))
    assert sum(ran) == 40 and sorted(seen) == sorted(ids) and len(set(seen)) == 40
    rows = await as_superuser(
        superuser_engine,
        "SELECT count(*) AS n FROM nexus.jobs WHERE id = ANY(:ids) AND status = 'succeeded'",
        ids=ids,
    )
    assert rows[0].n == 40


async def test_worker_records_handler_errors_with_safe_codes(
    worker_engine: AsyncEngine, superuser_engine: AsyncEngine
) -> None:
    await reset_jobs(superuser_engine)
    safe = await add_job(superuser_engine, kind="safe")
    crash = await add_job(superuser_engine, kind="crash")
    fatal = await add_job(superuser_engine, kind="fatal")

    async def raise_safe(ctx: JobContext) -> None:
        raise JobError("quota", "slow down")

    async def raise_crash(ctx: JobContext) -> None:
        raise ValueError("secret document text must never be stored")

    async def raise_fatal(ctx: JobContext) -> None:
        raise JobError("bad_input", "cannot work", retryable=False)

    sessions = create_session_factory(worker_engine)
    worker = Worker(
        JobQueue(sessions, retry_base_seconds=0, retry_max_seconds=0),
        sessions,
        {"safe": raise_safe, "crash": raise_crash, "fatal": raise_fatal},
    )
    await worker.drain(3)
    assert (await job(superuser_engine, safe)).last_error == "quota: slow down"
    crashed = await job(superuser_engine, crash)
    assert crashed.last_error == "internal_error: ValueError" and "secret" not in crashed.last_error
    assert (await job(superuser_engine, fatal)).status == "dead"


async def test_only_registered_kinds_are_claimed(
    worker_engine: AsyncEngine, superuser_engine: AsyncEngine
) -> None:
    await reset_jobs(superuser_engine)
    other = await add_job(superuser_engine, kind="unknown")
    sessions = create_session_factory(worker_engine)

    async def noop(ctx: JobContext) -> None: ...

    worker = Worker(JobQueue(sessions), sessions, {"known": noop})
    assert await worker.drain() == 0
    assert (await job(superuser_engine, other)).status == "queued"

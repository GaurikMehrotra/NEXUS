"""PostgreSQL job queue (ADR-005).

Jobs are rows in ``nexus.jobs`` written in the same transaction as the change that needs
them, so a job exists if and only if the change committed. Payloads carry identifiers and
options only, never content.

Workers claim with ``FOR UPDATE SKIP LOCKED`` and hold a lease that a heartbeat renews. A
job whose lease expired is reclaimable (the worker died); each claim counts as an attempt,
so a job that keeps killing its worker ends ``dead`` rather than looping forever. Failures
back off exponentially with jitter. Handlers must be idempotent: delivery is at-least-once.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
from app.db.engine import SessionFactory
from app.db.models import Job


async def enqueue(
    session: AsyncSession,
    *,
    org_id: UUID,
    kind: str,
    payload: dict[str, Any],
    idempotency_key: str,
    priority: int = 100,
) -> None:
    """Queue a job; repeating the same ``idempotency_key`` is a no-op."""
    await session.execute(
        insert(Job)
        .values(
            id=uuid7(),
            org_id=org_id,
            kind=kind,
            payload=payload,
            priority=priority,
            idempotency_key=idempotency_key,
        )
        .on_conflict_do_nothing(index_elements=[Job.idempotency_key])
    )


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    org_id: UUID | None
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


def backoff_seconds(
    attempt: int, *, base: float, cap: float, rng: random.Random | None = None
) -> float:
    """Exponential backoff with jitter (50-100 % of the nominal delay), capped."""
    nominal = min(cap, base * (2 ** max(0, attempt - 1)))
    return float(nominal * (0.5 + 0.5 * (rng or random).random()))


# Dead-letter jobs whose lease expired after their last allowed attempt, then claim one.
_REAP = text("""
    UPDATE nexus.jobs
       SET status = 'dead', lease_owner = NULL, lease_expires_at = NULL,
           last_error = 'lease_expired: the worker stopped responding on the last attempt',
           finished_at = now(), updated_at = now()
     WHERE status = 'running' AND lease_expires_at < now() AND attempts >= max_attempts
""")

_CLAIM = text("""
    UPDATE nexus.jobs j
       SET status = 'running', lease_owner = :worker,
           lease_expires_at = now() + make_interval(secs => :lease),
           attempts = j.attempts + 1, updated_at = now()
     WHERE j.id = (
        SELECT id FROM nexus.jobs
         WHERE ((status = 'queued' AND run_after <= now())
                OR (status = 'running' AND lease_expires_at < now()))
           AND attempts < max_attempts
           AND (CAST(:kinds AS text[]) IS NULL OR kind = ANY (CAST(:kinds AS text[])))
         ORDER BY priority, run_after
         LIMIT 1
         FOR UPDATE SKIP LOCKED)
    RETURNING j.id, j.org_id, j.kind, j.payload, j.attempts, j.max_attempts
""")


class JobQueue:
    """The PostgreSQL implementation of the queue interface (enqueue, claim, ...)."""

    def __init__(
        self,
        sessions: SessionFactory,
        *,
        retry_base_seconds: float = 5.0,
        retry_max_seconds: float = 3600.0,
    ) -> None:
        self._sessions = sessions
        self._retry_base = retry_base_seconds
        self._retry_max = retry_max_seconds

    async def claim(
        self, worker_id: str, *, lease_seconds: int, kinds: list[str] | None = None
    ) -> ClaimedJob | None:
        async with self._sessions() as session, session.begin():
            await session.execute(_REAP)
            row = (
                await session.execute(
                    _CLAIM, {"worker": worker_id, "lease": lease_seconds, "kinds": kinds}
                )
            ).first()
        if row is None:
            return None
        return ClaimedJob(
            id=row.id,
            org_id=row.org_id,
            kind=row.kind,
            payload=row.payload,
            attempts=row.attempts,
            max_attempts=row.max_attempts,
        )

    async def heartbeat(self, job_id: UUID, worker_id: str, *, lease_seconds: int) -> bool:
        """Renew the lease; False means the lease was lost (another worker owns the job)."""
        async with self._sessions() as session, session.begin():
            result = await session.execute(
                text("""
                    UPDATE nexus.jobs
                       SET lease_expires_at = now() + make_interval(secs => :lease),
                           updated_at = now()
                     WHERE id = :id AND status = 'running' AND lease_owner = :worker
                """),
                {"id": job_id, "worker": worker_id, "lease": lease_seconds},
            )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def complete(self, job_id: UUID, worker_id: str) -> bool:
        async with self._sessions() as session, session.begin():
            result = await session.execute(
                text("""
                    UPDATE nexus.jobs
                       SET status = 'succeeded', lease_owner = NULL, lease_expires_at = NULL,
                           last_error = NULL, finished_at = now(), updated_at = now()
                     WHERE id = :id AND status = 'running' AND lease_owner = :worker
                """),
                {"id": job_id, "worker": worker_id},
            )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def fail(
        self, job: ClaimedJob, worker_id: str, *, code: str, message: str, retryable: bool = True
    ) -> str | None:
        """Record a failure. Returns the new status (``queued`` for a retry, ``dead``), or
        None if the lease was lost."""
        dead = (not retryable) or job.attempts >= job.max_attempts
        delay = backoff_seconds(job.attempts, base=self._retry_base, cap=self._retry_max)
        error = (f"{code}: {message}" if message else code)[:500]
        async with self._sessions() as session, session.begin():
            result = await session.execute(
                text("""
                    UPDATE nexus.jobs
                       SET status = CASE WHEN :dead THEN CAST('dead' AS nexus.job_status)
                                            ELSE CAST('queued' AS nexus.job_status) END,
                           lease_owner = NULL, lease_expires_at = NULL, last_error = :error,
                           run_after = CASE WHEN :dead THEN run_after
                                            ELSE now() + make_interval(secs => :delay) END,
                           finished_at = CASE WHEN :dead THEN now() ELSE NULL END,
                           updated_at = now()
                     WHERE id = :id AND status = 'running' AND lease_owner = :worker
                 RETURNING status
                """),
                {"id": job.id, "worker": worker_id, "dead": dead, "error": error, "delay": delay},
            )
            row = result.first()
        return str(row.status) if row else None

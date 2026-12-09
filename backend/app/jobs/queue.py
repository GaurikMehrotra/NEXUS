"""Job queue entry point (ADR-005). Phase 3 only enqueues; workers arrive in Phase 4.

Jobs are rows in ``nexus.jobs`` written in the same transaction as the change that
needs them, so a job exists if and only if the change committed. Payloads carry
identifiers and options only, never content.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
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

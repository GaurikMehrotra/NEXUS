"""Transactions carrying the row-level-security context (ADR-007).

Every unit of work that touches tenant data runs inside ``scoped_transaction``.
It sets ``app.user_id`` and ``app.org_id`` with ``set_config(..., is_local => true)``,
which PostgreSQL discards at the end of the transaction. A pooled connection can
therefore never carry one request's tenant context into another request, and the
mechanism works behind transaction-mode connection poolers.

RLS policies read the values through ``nexus.current_user_id()`` and
``nexus.current_org_id()``; when unset they return NULL and tenant tables
return no rows (fail closed).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import SessionFactory

_SET_CONTEXT = text(
    "SELECT set_config('app.user_id', :user_id, true), set_config('app.org_id', :org_id, true)"
)


@asynccontextmanager
async def scoped_transaction(
    sessions: SessionFactory, *, user_id: UUID | None = None, org_id: UUID | None = None
) -> AsyncIterator[AsyncSession]:
    """Open a session and transaction with the given RLS context.

    Commits on success, rolls back on any exception.
    """
    async with sessions() as session, session.begin():
        await session.execute(
            _SET_CONTEXT,
            {
                "user_id": str(user_id) if user_id else "",
                "org_id": str(org_id) if org_id else "",
            },
        )
        yield session


async def set_context(
    session: AsyncSession,
    *,
    org_id: UUID | None = None,
    invitation_token_hash: bytes | None = None,
) -> None:
    """Change the RLS context inside an open transaction (still transaction-local).

    Used when the organization is only known after a lookup, e.g. accepting an
    invitation (the token selects the organization) or creating one.
    """
    if org_id is not None:
        await session.execute(
            text("SELECT set_config('app.org_id', :org_id, true)"), {"org_id": str(org_id)}
        )
    if invitation_token_hash is not None:
        await session.execute(
            text("SELECT set_config('app.invitation_token_hash', :hash, true)"),
            {"hash": invitation_token_hash.hex()},
        )

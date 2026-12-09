"""The caller's authorized version set, resolved by PostgreSQL (the authority)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def authorized_version_ids(session: AsyncSession, user_id: UUID, org_id: UUID) -> list[UUID]:
    query = text("SELECT version_id FROM nexus.authorized_versions(:u, :o)")
    rows = await session.execute(query, {"u": user_id, "o": org_id})
    return [r.version_id for r in rows]


async def authorized_among(
    session: AsyncSession, user_id: UUID, org_id: UUID, versions: list[UUID]
) -> set[UUID]:
    """Which of ``versions`` the user may read now (cost grows with ``versions`` only)."""
    if not versions:
        return set()
    query = text(
        "SELECT version_id FROM nexus.authorized_versions_among(:u, :o, CAST(:v AS uuid[]))"
    )
    rows = await session.execute(query, {"u": user_id, "o": org_id, "v": versions})
    return {r.version_id for r in rows}

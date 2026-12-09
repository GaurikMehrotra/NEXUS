"""Row-level-security context: transaction-scoped, fail-closed, never leaks across requests."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.engine import create_session_factory
from app.db.session import scoped_transaction

ORG_A, ORG_B = uuid.uuid4(), uuid.uuid4()
USER = uuid.uuid4()


async def context(engine: AsyncEngine) -> tuple[object, object]:
    async with engine.connect() as conn:
        row = (
            await conn.execute(text("SELECT nexus.current_org_id(), nexus.current_user_id()"))
        ).one()
    return row[0], row[1]


async def test_context_is_visible_inside_and_cleared_after_transaction(
    api_engine: AsyncEngine,
) -> None:
    sessions = create_session_factory(api_engine)  # pool_size=1: the same connection is reused
    async with scoped_transaction(sessions, user_id=USER, org_id=ORG_A) as session:
        row = (
            await session.execute(text("SELECT nexus.current_org_id(), nexus.current_user_id()"))
        ).one()
        assert (row[0], row[1]) == (ORG_A, USER)
    assert await context(api_engine) == (None, None)


async def test_context_is_cleared_after_rollback(api_engine: AsyncEngine) -> None:
    sessions = create_session_factory(api_engine)
    with pytest.raises(RuntimeError):
        async with scoped_transaction(sessions, org_id=ORG_B):
            raise RuntimeError("abort")
    assert await context(api_engine) == (None, None)


async def test_unset_context_is_null(api_engine: AsyncEngine) -> None:
    sessions = create_session_factory(api_engine)
    async with scoped_transaction(sessions) as session:
        assert (await session.execute(text("SELECT nexus.current_org_id()"))).scalar() is None


async def test_malformed_context_is_rejected(api_engine: AsyncEngine) -> None:
    async with api_engine.connect() as conn:
        await conn.execute(text("SELECT set_config('app.org_id', 'not-a-uuid', true)"))
        with pytest.raises(DBAPIError, match="invalid input syntax for type uuid"):
            await conn.execute(text("SELECT nexus.current_org_id()"))


@pytest.fixture
async def rls_probe(migrator_engine: AsyncEngine) -> AsyncIterator[None]:
    """A throwaway tenant table with the same policy shape Phase 2 tables will use."""
    async with migrator_engine.begin() as conn:
        await conn.execute(text("CREATE TABLE nexus.rls_probe (org_id uuid NOT NULL, label text)"))
        await conn.execute(text("ALTER TABLE nexus.rls_probe ENABLE ROW LEVEL SECURITY"))
        await conn.execute(text("ALTER TABLE nexus.rls_probe FORCE ROW LEVEL SECURITY"))
        await conn.execute(
            text(
                "CREATE POLICY tenant_isolation ON nexus.rls_probe "
                "USING (org_id = nexus.current_org_id()) "
                "WITH CHECK (org_id = nexus.current_org_id())"
            )
        )
        for org, label in ((ORG_A, "a1"), (ORG_A, "a2"), (ORG_B, "b1")):
            await conn.execute(text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org)})
            await conn.execute(
                text("INSERT INTO nexus.rls_probe VALUES (:o, :l)"), {"o": org, "l": label}
            )
    yield
    async with migrator_engine.begin() as conn:
        await conn.execute(text("DROP TABLE nexus.rls_probe"))


@pytest.mark.usefixtures("rls_probe")
async def test_policy_isolates_tenants_even_without_application_filters(
    api_engine: AsyncEngine,
) -> None:
    sessions = create_session_factory(api_engine)
    query = text("SELECT label FROM nexus.rls_probe ORDER BY label")  # deliberately unfiltered

    async with scoped_transaction(sessions, org_id=ORG_A) as session:
        assert list((await session.execute(query)).scalars()) == ["a1", "a2"]
    async with scoped_transaction(sessions, org_id=ORG_B) as session:
        assert list((await session.execute(query)).scalars()) == ["b1"]
    async with scoped_transaction(sessions) as session:
        assert list((await session.execute(query)).scalars()) == []  # fail closed


@pytest.mark.usefixtures("rls_probe")
async def test_policy_blocks_writes_into_another_tenant(api_engine: AsyncEngine) -> None:
    sessions = create_session_factory(api_engine)
    with pytest.raises(DBAPIError, match="row-level security"):
        async with scoped_transaction(sessions, org_id=ORG_A) as session:
            await session.execute(
                text("INSERT INTO nexus.rls_probe VALUES (:o, 'forged')"), {"o": ORG_B}
            )
    async with scoped_transaction(sessions, org_id=ORG_A) as session:
        updated = await session.execute(text("UPDATE nexus.rls_probe SET label = 'x'"))
        assert updated.rowcount == 2  # type: ignore[attr-defined]  # only org A's rows

"""Migration cycle and database privilege boundaries (ADR-007, threat T-05)."""

from __future__ import annotations

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.conftest import BACKEND_DIR, alembic

HEAD = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini")).get_current_head()


async def scalar(engine: AsyncEngine, sql: str) -> object:
    async with engine.connect() as conn:
        return (await conn.execute(text(sql))).scalar()


async def test_upgrade_downgrade_upgrade_cycle(superuser_engine: AsyncEngine) -> None:
    alembic("downgrade", "base")
    assert (
        await scalar(superuser_engine, "SELECT count(*) FROM pg_namespace WHERE nspname='nexus'")
        == 0
    )
    # Default privileges for the dropped schema must not linger.
    assert await scalar(superuser_engine, "SELECT count(*) FROM pg_default_acl") == 0
    assert await scalar(superuser_engine, "SELECT count(*) FROM nexus_meta.alembic_version") == 0

    alembic("upgrade", "head")
    assert (
        await scalar(superuser_engine, "SELECT version_num FROM nexus_meta.alembic_version") == HEAD
    )
    assert (
        await scalar(superuser_engine, "SELECT count(*) FROM pg_namespace WHERE nspname='nexus'")
        == 1
    )

    # Idempotent: running upgrade at head changes nothing.
    alembic("upgrade", "head")
    assert await scalar(superuser_engine, "SELECT count(*) FROM nexus_meta.alembic_version") == 1


@pytest.mark.parametrize(
    "role", ["nexus_api", "nexus_jobs", "nexus_app", "nexus_worker", "nexus_migrator"]
)
async def test_nexus_roles_have_no_elevated_attributes(
    superuser_engine: AsyncEngine, role: str
) -> None:
    async with superuser_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb "
                    "FROM pg_roles WHERE rolname = :r"
                ),
                {"r": role},
            )
        ).one()
    assert tuple(row) == (False, False, False, False)


@pytest.mark.parametrize("role", ["anon", "authenticated", "public"])
@pytest.mark.parametrize("schema", ["nexus", "nexus_meta"])
async def test_supabase_api_roles_and_public_have_no_access(
    superuser_engine: AsyncEngine, role: str, schema: str
) -> None:
    async with superuser_engine.connect() as conn:
        for privilege in ("USAGE", "CREATE"):
            allowed = (
                await conn.execute(
                    text("SELECT has_schema_privilege(:role, :schema, :priv)"),
                    {"role": role, "schema": schema, "priv": privilege},
                )
            ).scalar()
            assert allowed is False, f"{role} has {privilege} on {schema}"


async def test_app_role_cannot_create_objects(api_engine: AsyncEngine) -> None:
    for ddl in (
        "CREATE TABLE nexus.probe (id int)",
        "CREATE TABLE public.probe (id int)",
        "CREATE SCHEMA rogue",
    ):
        async with api_engine.connect() as conn:
            with pytest.raises(ProgrammingError, match="permission denied"):
                await conn.execute(text(ddl))


async def test_default_privileges_grant_dml_but_not_ddl(
    migrator_engine: AsyncEngine, api_engine: AsyncEngine
) -> None:
    async with migrator_engine.begin() as conn:
        await conn.execute(text("CREATE TABLE nexus.dml_probe (id int PRIMARY KEY, v text)"))
    try:
        async with api_engine.begin() as conn:
            await conn.execute(text("INSERT INTO nexus.dml_probe VALUES (1, 'a')"))
            await conn.execute(text("UPDATE nexus.dml_probe SET v = 'b'"))
            assert (await conn.execute(text("SELECT v FROM nexus.dml_probe"))).scalar() == "b"
            await conn.execute(text("DELETE FROM nexus.dml_probe"))
        for ddl in (
            "DROP TABLE nexus.dml_probe",
            "ALTER TABLE nexus.dml_probe ADD COLUMN x int",
            "TRUNCATE nexus.dml_probe",
        ):
            async with api_engine.connect() as conn:
                with pytest.raises(ProgrammingError, match=r"must be owner|permission denied"):
                    await conn.execute(text(ddl))
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(text("DROP TABLE nexus.dml_probe"))


async def test_app_role_can_read_schema_revision_only(api_engine: AsyncEngine) -> None:
    assert await scalar(api_engine, "SELECT version_num FROM nexus_meta.alembic_version") == HEAD
    async with api_engine.connect() as conn:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await conn.execute(text("UPDATE nexus_meta.alembic_version SET version_num = 'x'"))


async def test_public_cannot_execute_context_functions(superuser_engine: AsyncEngine) -> None:
    for fn in ("nexus.current_org_id()", "nexus.current_user_id()"):
        for role, expected in (("anon", False), ("nexus_api", True), ("nexus_jobs", True)):
            allowed = await scalar(
                superuser_engine, f"SELECT has_function_privilege('{role}', '{fn}', 'EXECUTE')"
            )
            assert allowed is expected, (role, fn)

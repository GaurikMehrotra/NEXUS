"""The SQLAlchemy models must match what the migrations create (``alembic check``)."""

from __future__ import annotations

from typing import Any

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Column, MetaData, Text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import Base
from tests.integration.conftest import alembic


def _diff(metadata: MetaData) -> Any:
    def run(connection: Any) -> Any:
        context = MigrationContext.configure(
            connection,
            opts={
                "include_schemas": True,
                "include_name": lambda name, type_, _parent: (
                    name == "nexus" if type_ == "schema" else True
                ),
            },
        )
        return compare_metadata(context, metadata)

    return run


def test_alembic_check_reports_no_drift() -> None:
    result = alembic("check")
    assert "No new upgrade operations detected" in result.stdout + result.stderr


async def test_drift_detection_is_not_vacuous(migrator_engine: AsyncEngine) -> None:
    async with migrator_engine.connect() as connection:
        assert await connection.run_sync(_diff(Base.metadata)) == []

    drifted = MetaData(schema="nexus")
    for table in Base.metadata.tables.values():
        table.to_metadata(drifted, schema="nexus")
    drifted.tables["nexus.groups"].append_column(Column("unmigrated", Text))
    async with migrator_engine.connect() as connection:
        diff = await connection.run_sync(_diff(drifted))
    assert any(op[0] == "add_column" and op[3].name == "unmigrated" for op in diff), diff

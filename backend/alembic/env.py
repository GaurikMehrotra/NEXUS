"""Alembic environment.

Migrations run as ``nexus_migrator`` (NEXUS_MIGRATION_DATABASE_URL). The version
table lives in its own schema, ``nexus_meta``, so that downgrading to base (which
drops the ``nexus`` schema) never drops Alembic's own bookkeeping. Neither
schema is exposed through Supabase's Data API.
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from sqlalchemy import Connection, pool, text
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context

config = context.config
if config.config_file_name is not None and not config.attributes.get("skip_logging_config"):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

VERSION_SCHEMA = "nexus_meta"
target_metadata = None  # models arrive in Phase 2; migrations are explicit


def _database_url() -> str:
    url = config.attributes.get("database_url") or os.environ.get("NEXUS_MIGRATION_DATABASE_URL")
    if not url:
        raise SystemExit("NEXUS_MIGRATION_DATABASE_URL is not set")
    return str(url)


def _run(connection: Connection) -> None:
    connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {VERSION_SCHEMA}"))
    connection.execute(text(f"REVOKE ALL ON SCHEMA {VERSION_SCHEMA} FROM PUBLIC"))
    connection.commit()
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_schema=VERSION_SCHEMA,
        transaction_per_migration=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_database_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline SQL generation is not supported; run against a database")
asyncio.run(_run_async())

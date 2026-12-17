"""Integration fixtures: real PostgreSQL with pgvector (nexus_test) and S3 storage."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.main import create_app
from tests.conftest import TEST_DB, TEST_MIGRATION_DB, TEST_SUPERUSER_DB, make_settings
from tests.integration.harness import World, world_for
from tests.integration.ingest_harness import keyword_only, pipeline  # noqa: F401  (fixtures)

BACKEND_DIR = Path(__file__).resolve().parents[2]


def alembic(*args: str) -> subprocess.CompletedProcess[str]:
    """Run Alembic as the migrator against the test database, in a subprocess."""
    env = {**os.environ, "NEXUS_MIGRATION_DATABASE_URL": TEST_MIGRATION_DB}
    result = subprocess.run(  # noqa: S603 - fixed arguments, test-only
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(f"alembic {' '.join(args)} failed:\n{result.stderr}")
    return result


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Iterator[None]:
    alembic("upgrade", "head")
    yield
    alembic("upgrade", "head")  # leave the test database at head even if a test downgraded


async def _engine(url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(url, pool_size=1, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def api_engine() -> AsyncIterator[AsyncEngine]:
    async for engine in _engine(TEST_DB):
        yield engine


@pytest.fixture
async def migrator_engine() -> AsyncIterator[AsyncEngine]:
    async for engine in _engine(TEST_MIGRATION_DB):
        yield engine


@pytest.fixture
async def superuser_engine() -> AsyncIterator[AsyncEngine]:
    async for engine in _engine(TEST_SUPERUSER_DB):
        yield engine


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in str(item.path):
            item.add_marker(pytest.mark.integration)


@pytest.fixture
async def world() -> AsyncIterator[World]:
    async for w in world_for(create_app(make_settings())):
        yield w

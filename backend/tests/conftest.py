"""Shared test fixtures.

Tests never read the developer's .env or NEXUS_* environment: settings are built
explicitly. Integration tests use the docker compose services and the dedicated
``nexus_test`` database; their URLs can be overridden with NEXUS_TEST_* variables.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI

from app.core.settings import Settings
from app.main import create_app

TEST_DB = os.environ.get(
    "NEXUS_TEST_DATABASE_URL",
    "postgresql+asyncpg://nexus_api:api-dev-only@localhost:5432/nexus_test",
)
TEST_MIGRATION_DB = os.environ.get(
    "NEXUS_TEST_MIGRATION_DATABASE_URL",
    "postgresql+asyncpg://nexus_migrator:migrator-dev-only@localhost:5432/nexus_test",
)
TEST_SUPERUSER_DB = os.environ.get(
    "NEXUS_TEST_SUPERUSER_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres-dev-only@localhost:5432/nexus_test",
)
TEST_WORKER_DB = os.environ.get(
    "NEXUS_TEST_WORKER_DATABASE_URL",
    "postgresql+asyncpg://nexus_jobs:jobs-dev-only@localhost:5432/nexus_test",
)
TEST_QDRANT_URL = os.environ.get("NEXUS_TEST_QDRANT_URL", "http://localhost:6333")
TEST_S3_URL = os.environ.get("NEXUS_TEST_S3_ENDPOINT_URL", "http://localhost:7070")

# An address nothing listens on, for "dependency down" tests.
UNREACHABLE_PORT = 1


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": "test",
        "log_level": "INFO",
        "database_url": TEST_DB,
        "qdrant_url": TEST_QDRANT_URL,
        "qdrant_api_key": "qdrant-dev-only",
        "s3_endpoint_url": TEST_S3_URL,
        "s3_bucket": "nexus-documents",
        "s3_access_key_id": "nexus-dev-access-key",
        "s3_secret_access_key": "nexus-dev-secret-key-only",
        "cors_origins": ["http://localhost:3000"],
        "health_check_timeout_seconds": 2.0,
        # Tests inject a deterministic embedder where they need one; the real model is
        # exercised by the tests marked ``real_model``.
        "embedding_provider": "none",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture(autouse=True)
def _isolate_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("NEXUS_") and not key.startswith("NEXUS_TEST_"):
            monkeypatch.delenv(key)


async def client_for(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    """Client for an app whose dependencies are never contacted (unit tests)."""
    async for c in client_for(create_app(make_settings())):
        yield c

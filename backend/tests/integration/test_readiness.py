"""Readiness against real dependencies, including each one being down or misconfigured."""

from __future__ import annotations

from typing import Any

import httpx

from app.main import create_app
from tests.conftest import TEST_DB, UNREACHABLE_PORT, client_for, make_settings
from tests.integration.conftest import alembic

BAD_DB_PORT = TEST_DB.replace(":5432/", f":{UNREACHABLE_PORT}/")
BAD_DB_PASSWORD = TEST_DB.replace("api-dev-only", "wrong-password")


async def readiness(**overrides: Any) -> httpx.Response:
    async for client in client_for(create_app(make_settings(**overrides))):
        return await client.get("/api/v1/health/ready")
    raise AssertionError("unreachable")


def check(response: httpx.Response, name: str) -> dict[str, Any]:
    result: dict[str, Any] = response.json()["checks"][name]
    return result


def assert_only_down(response: httpx.Response, name: str, error: str) -> None:
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert check(response, name) == {**check(response, name), "status": "down", "error": error}
    others = {k: v["status"] for k, v in body["checks"].items() if k != name}
    assert set(others.values()) == {"up"}, others


async def test_ready_when_all_dependencies_are_up() -> None:
    response = await readiness()
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert set(body["checks"]) == {"database", "vector_store", "object_storage"}
    assert all(c["status"] == "up" and c["error"] is None for c in body["checks"].values())
    assert response.headers["cache-control"] == "no-store"


async def test_database_unreachable() -> None:
    assert_only_down(await readiness(database_url=BAD_DB_PORT), "database", "unavailable")


async def test_database_wrong_credentials() -> None:
    assert_only_down(await readiness(database_url=BAD_DB_PASSWORD), "database", "unauthorized")


async def test_database_schema_not_at_expected_revision() -> None:
    alembic("downgrade", "base")
    try:
        assert_only_down(await readiness(), "database", "schema_outdated")
    finally:
        alembic("upgrade", "head")


async def test_vector_store_unreachable() -> None:
    response = await readiness(qdrant_url=f"http://localhost:{UNREACHABLE_PORT}")
    assert_only_down(response, "vector_store", "unavailable")


async def test_vector_store_wrong_api_key() -> None:
    response = await readiness(qdrant_api_key="wrong-key-value")
    assert_only_down(response, "vector_store", "unauthorized")


async def test_storage_unreachable() -> None:
    response = await readiness(s3_endpoint_url=f"http://localhost:{UNREACHABLE_PORT}")
    assert_only_down(response, "object_storage", "unavailable")


async def test_storage_wrong_secret() -> None:
    response = await readiness(s3_secret_access_key="wrong-secret-value")
    assert_only_down(response, "object_storage", "unauthorized")


async def test_storage_missing_bucket() -> None:
    response = await readiness(s3_bucket="no-such-bucket")
    assert_only_down(response, "object_storage", "unavailable")


async def test_response_never_contains_credentials_or_hosts() -> None:
    response = await readiness(database_url=BAD_DB_PASSWORD, qdrant_api_key="wrong-key-value")
    for leaked in ("wrong-password", "wrong-key-value", "localhost", "5432", "nexus_api"):
        assert leaked not in response.text

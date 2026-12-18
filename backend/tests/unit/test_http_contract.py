"""Request IDs, problem+json errors, CORS and docs exposure."""

from __future__ import annotations

import re

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError

from app.core.errors import ProblemError
from app.main import create_app
from tests.conftest import client_for, make_settings

HEX_ID = re.compile(r"[0-9a-f]{32}")


class _DriverError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"driver error {sqlstate}")
        self.sqlstate = sqlstate


class Body(BaseModel):
    name: str
    count: int


def app_with_test_routes() -> FastAPI:
    app = create_app(make_settings())

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("internal detail: SELECT * FROM secrets /srv/app/file.py")

    @app.post("/echo")
    async def echo(body: Body) -> Body:
        return body

    @app.get("/db/{sqlstate}")
    async def db_failure(sqlstate: str) -> None:
        raise DBAPIError("SELECT 1", {}, _DriverError(sqlstate))

    @app.get("/teapot")
    async def teapot() -> None:
        raise ProblemError(409, "Version conflict.")

    return app


@pytest.fixture
async def test_client() -> httpx.AsyncClient:  # type: ignore[misc]
    async for client in client_for(app_with_test_routes()):
        yield client


async def test_generates_request_id_when_absent(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
    assert HEX_ID.fullmatch(response.headers["x-request-id"])


async def test_keeps_valid_client_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-DEF_123"})
    assert response.headers["x-request-id"] == "abc-DEF_123"


@pytest.mark.parametrize("bad", ["has space", "a" * 65, "semi;colon", "<script>", ""])
async def test_replaces_invalid_client_request_id(client: httpx.AsyncClient, bad: str) -> None:
    response = await client.get("/api/v1/health/live", headers={"X-Request-ID": bad})
    assert HEX_ID.fullmatch(response.headers["x-request-id"])


async def test_unknown_route_is_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist", headers={"X-Request-ID": "rid-1"})
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["type"] == "nexus:errors/not-found"
    assert body["status"] == 404
    assert body["request_id"] == "rid-1"


async def test_wrong_method_is_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/v1/health/live")
    assert response.status_code == 405
    assert response.json()["type"] == "nexus:errors/method-not-allowed"


async def test_unhandled_exception_hides_internals(test_client: httpx.AsyncClient) -> None:
    response = await test_client.get("/boom", headers={"X-Request-ID": "rid-500"})
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["x-request-id"] == "rid-500"
    body = response.json()
    assert body == {
        "type": "nexus:errors/internal",
        "title": "Internal Server Error",
        "status": 500,
        "detail": "An unexpected error occurred.",
        "request_id": "rid-500",
    }
    for leaked in ("SELECT", "secrets", "file.py", "Traceback", "RuntimeError"):
        assert leaked not in response.text


async def test_validation_errors_list_fields_without_echoing_input(
    test_client: httpx.AsyncClient,
) -> None:
    response = await test_client.post("/echo", json={"name": "visible-input", "count": "NaN!"})
    assert response.status_code == 422
    body = response.json()
    assert body["type"] == "nexus:errors/validation"
    assert body["errors"][0]["loc"] == ["body", "count"]
    assert "visible-input" not in response.text
    assert "NaN!" not in response.text


async def test_problem_error_from_services(test_client: httpx.AsyncClient) -> None:
    response = await test_client.get("/teapot")
    assert response.status_code == 409
    assert response.json()["detail"] == "Version conflict."
    assert response.json()["type"] == "nexus:errors/conflict"


async def test_cors_allows_only_configured_origins(client: httpx.AsyncClient) -> None:
    allowed = await client.options(
        "/api/v1/health/ready",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
    )
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "x-request-id" in allowed.headers

    denied = await client.get("/api/v1/health/live", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in denied.headers


async def test_openapi_is_served_and_docs_follow_settings() -> None:
    async for client in client_for(create_app(make_settings(docs_enabled=True))):
        assert (await client.get("/api/v1/openapi.json")).status_code == 200
        assert (await client.get("/api/v1/docs")).status_code == 200
    async for client in client_for(create_app(make_settings(docs_enabled=False))):
        assert (await client.get("/api/v1/openapi.json")).status_code == 200
        assert (await client.get("/api/v1/docs")).status_code == 404


async def test_meta_reports_what_is_configured_honestly(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/v1/meta")).json()
    assert body["name"] == "nexus"
    assert body["environment"] == "test"
    # The test settings configure no embedding, generation or reranking model.
    assert body["features"] == {
        "authentication": True,
        "documents": True,
        "retrieval": True,
        "dense_retrieval": False,
        "generation": False,
        "reranking": False,
    }


@pytest.mark.parametrize("sqlstate", ["40001", "40P01"])
async def test_concurrent_update_conflicts_are_retryable_409(
    test_client: httpx.AsyncClient, sqlstate: str
) -> None:
    response = await test_client.get(f"/db/{sqlstate}")
    assert response.status_code == 409
    assert response.headers["retry-after"] == "1"
    assert response.json()["type"] == "nexus:errors/concurrent-update"


async def test_other_database_errors_are_opaque_500s(test_client: httpx.AsyncClient) -> None:
    response = await test_client.get("/db/23505")
    assert response.status_code == 500
    assert "23505" not in response.text
    assert "SELECT" not in response.text

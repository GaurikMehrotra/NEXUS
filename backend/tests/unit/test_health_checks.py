"""Readiness aggregation and error categorisation, with fake dependencies."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from botocore.exceptions import ClientError
from qdrant_client.http.exceptions import UnexpectedResponse

from app.health.checks import SchemaOutdatedError, categorize, expected_schema_heads, run_checks


async def ok() -> None:
    return None


async def refused() -> None:
    raise ConnectionRefusedError("connect to 10.0.0.1:5432 refused, password=hunter2")


async def slow() -> None:
    await asyncio.sleep(5)


async def test_all_up_is_ready() -> None:
    report = await run_checks({"a": ok, "b": ok}, limit_seconds=1)
    assert report.status == "ready"
    assert {s.status for s in report.checks.values()} == {"up"}


async def test_one_failure_is_not_ready_and_others_still_reported() -> None:
    report = await run_checks({"a": ok, "b": refused}, limit_seconds=1)
    assert report.status == "not_ready"
    assert report.checks["a"].status == "up"
    assert report.checks["b"].status == "down"
    assert report.checks["b"].error == "unavailable"


async def test_checks_time_out_and_run_concurrently() -> None:
    loop = asyncio.get_running_loop()
    started = loop.time()
    report = await run_checks({"a": slow, "b": slow, "c": slow}, limit_seconds=0.2)
    assert loop.time() - started < 1.0  # concurrent, bounded by the timeout
    assert {s.error for s in report.checks.values()} == {"timeout"}


async def test_failure_details_are_not_exposed() -> None:
    report = await run_checks({"db": refused}, limit_seconds=1)
    assert "hunter2" not in report.model_dump_json()
    assert "10.0.0.1" not in report.model_dump_json()


def wrapped(inner: BaseException) -> BaseException:
    """Simulate a client library re-raising a transport error as its own type."""
    try:
        try:
            raise inner
        except Exception as exc:
            raise RuntimeError("client failure") from exc
    except RuntimeError as outer:
        return outer


def _client_error(code: str, status: int) -> ClientError:
    response: Any = {
        "Error": {"Code": code, "Message": "x"},
        "ResponseMetadata": {"HTTPStatusCode": status},
    }
    return ClientError(response, "HeadBucket")


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (TimeoutError(), "timeout"),
        (SchemaOutdatedError(), "schema_outdated"),
        (ConnectionRefusedError(), "unavailable"),
        (_client_error("403", 403), "unauthorized"),
        (_client_error("InvalidAccessKeyId", 403), "unauthorized"),
        (_client_error("404", 404), "unavailable"),
        (_client_error("InternalError", 500), "error"),
        (UnexpectedResponse(401, "Unauthorized", b"", httpx.Headers()), "unauthorized"),
        (ValueError("weird"), "error"),
        (wrapped(httpx.ConnectError("refused")), "unavailable"),
        (wrapped(httpx.ReadTimeout("slow")), "timeout"),
    ],
)
def test_categorize(exc: BaseException, expected: str) -> None:
    assert categorize(exc) == expected


def test_expected_schema_heads_reads_migrations() -> None:
    # A single linear history; the head is the newest revision file.
    versions = Path(__file__).parents[2] / "alembic" / "versions"
    newest = max(p.name for p in versions.glob("*.py"))
    assert expected_schema_heads() == {newest.split("_")[1]}

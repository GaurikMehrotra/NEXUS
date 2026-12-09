"""Credentials never appear in log output."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator

import httpx
import pytest
import structlog

from app.core.logging import REDACTED, Redactor, configure_logging, get_logger
from app.main import create_app
from tests.conftest import client_for, make_settings

SECRET = "super-secret-value-12345"
BEARER = "Bearer eyJhbGciOiJSUzI1NiJ9.payload.signature"


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    configure_logging("DEBUG", [SECRET], stream=stream)
    yield stream
    logging.getLogger().handlers = []
    structlog.reset_defaults()


def lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


def test_output_is_json_with_level_and_timestamp(log_stream: io.StringIO) -> None:
    get_logger("t").info("hello", answer=42)
    (record,) = lines(log_stream)
    assert record["event"] == "hello"
    assert record["answer"] == 42
    assert record["level"] == "info"
    assert "timestamp" in record


def test_sensitive_keys_are_redacted_at_any_depth(log_stream: io.StringIO) -> None:
    get_logger("t").info(
        "request",
        headers={"Authorization": BEARER, "Cookie": "sid=abc", "Accept": "json"},
        nested=[{"api_key": "k-123", "password": "pw"}],
        access_token="tok",
    )
    output = log_stream.getvalue()
    for leaked in (BEARER, "sid=abc", "k-123", '"pw"', '"tok"'):
        assert leaked not in output
    (record,) = lines(log_stream)
    headers = record["headers"]
    assert isinstance(headers, dict)
    assert headers["Authorization"] == REDACTED
    assert headers["Accept"] == "json"
    assert record["access_token"] == REDACTED


def test_configured_secret_values_are_scrubbed_from_messages(log_stream: io.StringIO) -> None:
    get_logger("t").warning(f"connecting with {SECRET} failed", detail=f"dsn=x:{SECRET}@h")
    assert SECRET not in log_stream.getvalue()
    assert REDACTED in log_stream.getvalue()


def test_secrets_are_scrubbed_from_exception_tracebacks(log_stream: io.StringIO) -> None:
    try:
        raise RuntimeError(f"bad credentials {SECRET}")
    except RuntimeError:
        get_logger("t").exception("boom")
    assert SECRET not in log_stream.getvalue()
    assert "RuntimeError" in log_stream.getvalue()


def test_standard_library_loggers_are_redacted_too(log_stream: io.StringIO) -> None:
    logging.getLogger("thirdparty").error("token is %s", SECRET)
    assert SECRET not in log_stream.getvalue()


def test_short_values_are_not_used_as_scrub_patterns() -> None:
    # Scrubbing "a" would destroy every log line; very short values are ignored.
    assert Redactor(["a"]).scrub("banana") == "banana"


async def test_request_logs_never_contain_auth_headers_cookies_or_query_secrets() -> None:
    stream = io.StringIO()
    settings = make_settings(qdrant_api_key="qdrant-dev-only")
    app = create_app(settings)
    configure_logging("DEBUG", settings.secret_values(), stream=stream)
    try:
        async for client in client_for(app):
            response = await client.get(
                "/api/v1/meta?token=query-secret-999",
                headers={"Authorization": BEARER, "Cookie": "session=cookie-secret-888"},
            )
            assert response.status_code == 200
    finally:
        logging.getLogger().handlers = []
        structlog.reset_defaults()
    output = stream.getvalue()
    assert "/api/v1/meta" in output
    for leaked in ("eyJhbGciOiJSUzI1NiJ9", "cookie-secret-888", "query-secret-999"):
        assert leaked not in output


def test_httpx_is_quiet(log_stream: io.StringIO) -> None:
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    _ = httpx  # imported so the logger exists exactly as in production

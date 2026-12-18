"""Dependency checks for the readiness endpoint.

Each check runs concurrently with a timeout. Failures are reduced to a small set
of safe categories; details are logged server-side (redacted), never returned.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Literal

import httpx
from alembic.config import Config
from alembic.script import ScriptDirectory
from botocore.exceptions import ClientError
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.logging import get_logger

_log = get_logger("nexus.health")

ErrorCategory = Literal["timeout", "unavailable", "unauthorized", "schema_outdated", "error"]
Check = Callable[[], Awaitable[None]]

ALEMBIC_DIR = Path(__file__).resolve().parents[2] / "alembic"


class SchemaOutdatedError(Exception):
    """The database schema is not at the revision this build expects."""


class DependencyStatus(BaseModel):
    status: Literal["up", "down"]
    latency_ms: float
    error: ErrorCategory | None = None


class ReadinessReport(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, DependencyStatus]


def expected_schema_heads() -> set[str]:
    config = Config()
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    return set(ScriptDirectory.from_config(config).get_heads())


def database_check(engine: AsyncEngine, heads: set[str]) -> Check:
    async def check() -> None:
        # Connection/login failures propagate as-is. Once connected, failing to read
        # the revision (missing table, privileges not yet granted) means the schema
        # has not been migrated for this build.
        async with engine.connect() as conn:
            try:
                rows = await conn.execute(
                    text("SELECT version_num FROM nexus_meta.alembic_version")
                )
            except DBAPIError as exc:
                raise SchemaOutdatedError from exc
            current = {row[0] for row in rows}
        if current != heads:
            raise SchemaOutdatedError

    return check


def vector_index_check(engine: AsyncEngine) -> Check:
    """The vector index is pgvector inside the same PostgreSQL database (ADR-012): the
    ``vector`` extension must be installed and ``nexus.chunk_embeddings`` readable."""

    async def check() -> None:
        async with engine.connect() as conn:
            installed = await conn.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
            if installed is None:
                raise SchemaOutdatedError
            try:
                await conn.execute(text("SELECT 1 FROM nexus.chunk_embeddings LIMIT 0"))
            except DBAPIError as exc:
                raise SchemaOutdatedError from exc

    return check


def _sqlstate(exc: BaseException) -> str | None:
    """The PostgreSQL error code, if any: a five-character code, never message text."""
    for item in _chain(exc):
        code = getattr(item, "sqlstate", None) or getattr(item, "pgcode", None)
        if isinstance(code, str) and len(code) == 5 and code.isalnum():
            return code
    return None


def _chain(exc: BaseException) -> list[BaseException]:
    """The exception and its causes, outermost first (clients often wrap socket errors)."""
    seen: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and current not in seen:
        seen.append(current)
        current = current.__cause__ or current.__context__ or getattr(current, "source", None)
    return seen


def categorize(exc: BaseException) -> ErrorCategory:
    categories = [_categorize_one(e) for e in _chain(exc)]
    return next((c for c in categories if c != "error"), "error")


def _categorize_one(exc: BaseException) -> ErrorCategory:
    if isinstance(exc, TimeoutError | httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, SchemaOutdatedError):
        return "schema_outdated"
    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status in (401, 403) or code in {
            "403",
            "AccessDenied",
            "InvalidAccessKeyId",
            "SignatureDoesNotMatch",
        }:
            return "unauthorized"
        return "unavailable" if status == 404 or code in {"404", "NoSuchBucket"} else "error"
    if isinstance(exc, DBAPIError):
        message = str(exc.orig)
        if "password authentication failed" in message or "permission denied" in message:
            return "unauthorized"
        return "unavailable"
    if isinstance(exc, OSError | ConnectionError | httpx.TransportError):
        return "unavailable"
    name = type(exc).__name__.lower()
    if "connect" in name or "timeout" in name:
        return "unavailable"
    return "error"


async def _run(name: str, check: Check, limit_seconds: float) -> DependencyStatus:
    started = time.perf_counter()
    try:
        async with asyncio.timeout(limit_seconds):
            await check()
    except Exception as exc:  # noqa: BLE001 - every failure must become a report, not a 500
        latency = round((time.perf_counter() - started) * 1000, 2)
        category = categorize(exc)
        _log.warning(
            "dependency_check_failed",
            dependency=name,
            category=category,
            exc_type=type(exc).__name__,
            cause_type=type(_chain(exc)[-1]).__name__,
            sqlstate=_sqlstate(exc),
            latency_ms=latency,
        )
        return DependencyStatus(status="down", latency_ms=latency, error=category)
    return DependencyStatus(
        status="up", latency_ms=round((time.perf_counter() - started) * 1000, 2)
    )


async def run_checks(checks: Mapping[str, Check], limit_seconds: float) -> ReadinessReport:
    names = list(checks)
    results = await asyncio.gather(*(_run(n, checks[n], limit_seconds) for n in names))
    statuses = dict(zip(names, results, strict=True))
    ready = all(s.status == "up" for s in statuses.values())
    return ReadinessReport(status="ready" if ready else "not_ready", checks=statuses)

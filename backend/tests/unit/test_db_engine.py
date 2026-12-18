"""Engine configuration (no database connection is made)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext import asyncio as sa_asyncio

from app.db import engine as engine_module
from tests.conftest import make_settings


def captured_connect_args(monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def fake_create(url: str, **kwargs: Any) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(engine_module, "create_async_engine", fake_create)
    engine_module.create_engine(make_settings(**overrides))
    assert sa_asyncio  # the real factory is what production uses
    args: dict[str, Any] = captured["connect_args"]
    return args


def test_prepared_statements_enabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    args = captured_connect_args(monkeypatch)
    assert "statement_cache_size" not in args
    assert "prepared_statement_name_func" not in args
    assert args["server_settings"] == {"application_name": "nexus-api"}


def test_prepared_statements_disabled_for_transaction_poolers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = captured_connect_args(monkeypatch, db_disable_prepared_statements=True)
    assert args["statement_cache_size"] == 0
    assert args["prepared_statement_cache_size"] == 0
    name_func = args["prepared_statement_name_func"]
    first, second = name_func(), name_func()
    assert first != second
    assert first.startswith("__asyncpg_") and first.endswith("__")


def test_worker_engine_shares_pooler_settings() -> None:
    args = engine_module.connect_args(
        make_settings(db_disable_prepared_statements=True), "nexus-worker"
    )
    assert args["server_settings"] == {"application_name": "nexus-worker"}
    assert args["statement_cache_size"] == 0
    assert "prepared_statement_name_func" in args

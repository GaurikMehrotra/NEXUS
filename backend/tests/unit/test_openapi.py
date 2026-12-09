"""The OpenAPI export is what the frontend's typed client is generated from."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import openapi

FRONTEND_COPY = Path(__file__).parents[3] / "frontend" / "src" / "lib" / "api" / "openapi.json"


def export(capsys: pytest.CaptureFixture[str]) -> str:
    openapi.main()
    return capsys.readouterr().out


def test_export_is_valid_json_with_the_public_routes(capsys: pytest.CaptureFixture[str]) -> None:
    document = json.loads(export(capsys))
    assert document["openapi"].startswith("3.")
    assert {"/api/v1/health/live", "/api/v1/health/ready", "/api/v1/meta"} <= set(document["paths"])


def test_export_is_deterministic(capsys: pytest.CaptureFixture[str]) -> None:
    assert export(capsys) == export(capsys)


@pytest.mark.skipif(not FRONTEND_COPY.exists(), reason="frontend not checked out")
def test_frontend_copy_is_current(capsys: pytest.CaptureFixture[str]) -> None:
    assert export(capsys) == FRONTEND_COPY.read_text(encoding="utf-8"), (
        "frontend/src/lib/api/openapi.json is stale: regenerate it (see README) and run "
        "`pnpm gen:api` in frontend/"
    )

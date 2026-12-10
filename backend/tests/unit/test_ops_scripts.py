"""The deployment helper scripts (scripts/seed_demo.py, scripts/smoke.py) speak the real API.

They are standard-library only and talk HTTP, so these tests replace their transport and check
the requests against the API's own input models. Regression: the seed script once omitted the
organization slug the API requires and failed on every run.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.documents.router import CollectionCreate
from app.orgs.router import OrganizationCreate

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"nexus_script_{name}", SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_seed_requests_match_the_api_models(monkeypatch: pytest.MonkeyPatch) -> None:
    seed = load("seed_demo")
    sent: list[tuple[str, str, Any]] = []

    def fake_call(
        base: str, token: str, method: str, path: str, body: Any = None, raw: Any = None
    ) -> tuple[int, Any]:
        sent.append((method, path, body if raw is None else raw))
        if (method, path) == ("GET", "/api/v1/me/organizations"):
            return 200, []
        if (method, path) == ("POST", "/api/v1/orgs"):
            OrganizationCreate.model_validate(body)
            return 201, {"id": "org-1"}
        if path.endswith("/collections") and method == "GET":
            return 200, {"items": []}
        if path.endswith("/collections"):
            CollectionCreate.model_validate(body)
            return 201, {"id": "col-1", "name": body["name"]}
        if path.startswith("/api/v1/orgs/org-1/documents?") and method == "GET":
            return 200, {"items": []}
        return 201, {}

    monkeypatch.setattr(seed, "call", fake_call)
    monkeypatch.setenv("SEED_TOKEN", "t")
    monkeypatch.setattr(sys, "argv", ["seed_demo.py", "http://api.invalid"])
    assert seed.main() == 0
    uploads = [
        raw for method, path, raw in sent if method == "POST" and path.endswith("/documents")
    ]
    assert len(uploads) >= 10
    restricted = [body for body, _ in uploads if b'filename="executive-compensation.md"' in body]
    assert len(restricted) == 1 and b"\r\n\r\nrestricted\r\n" in restricted[0]


def test_smoke_reports_an_unreachable_api_without_crashing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    smoke = load("smoke")

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise ConnectionRefusedError

    monkeypatch.setattr(smoke.urllib.request, "urlopen", refuse)
    monkeypatch.setattr(sys, "argv", ["smoke.py", "http://api.invalid"])
    assert smoke.main() == 1
    assert "FAIL  readiness (HTTP 0)" in capsys.readouterr().out

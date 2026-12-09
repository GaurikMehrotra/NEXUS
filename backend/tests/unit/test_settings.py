"""Production refusal rules: one test per rule, plus the safe baseline."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.settings import Settings
from tests.conftest import make_settings

STRONG = "s3cure-Random-Value-1234567890"

PRODUCTION_OK: dict[str, Any] = {
    "env": "production",
    "auth_mode": "jwks",
    "debug": False,
    "docs_enabled": False,
    "database_url": f"postgresql+asyncpg://nexus_api:{STRONG}@db.example.com:5432/postgres",
    "qdrant_url": "https://qdrant.example.com",
    "qdrant_api_key": STRONG + "q",
    "s3_endpoint_url": "https://storage.example.com",
    "s3_access_key_id": "AKIAEXAMPLEPROD",
    "s3_secret_access_key": STRONG + "s",
    "cors_origins": ["https://nexus.example.com"],
}


def prod(**overrides: Any) -> Settings:
    return make_settings(**{**PRODUCTION_OK, **overrides})


def assert_refused(match: str, **overrides: Any) -> None:
    with pytest.raises(ValidationError, match=match) as info:
        prod(**overrides)
    assert "refusing to start in production" in str(info.value)


def test_hardened_production_configuration_is_accepted() -> None:
    settings = prod()
    assert settings.is_production


def test_refuses_dev_auth_mode() -> None:
    assert_refused("NEXUS_AUTH_MODE", auth_mode="dev")


def test_refuses_debug() -> None:
    assert_refused("NEXUS_DEBUG", debug=True)


def test_refuses_interactive_docs() -> None:
    assert_refused("NEXUS_DOCS_ENABLED", docs_enabled=True)


@pytest.mark.parametrize("password", ["api-dev-only", "short", ""])
def test_refuses_weak_database_password(password: str) -> None:
    url = f"postgresql+asyncpg://nexus_api:{password}@db.example.com/postgres"
    if not password:
        url = "postgresql+asyncpg://nexus_api@db.example.com/postgres"
    assert_refused("NEXUS_DATABASE_URL", database_url=url)


@pytest.mark.parametrize("key", [None, "qdrant-dev-only", "tooshort"])
def test_refuses_missing_or_default_qdrant_key(key: str | None) -> None:
    assert_refused("NEXUS_QDRANT_API_KEY", qdrant_api_key=key)


def test_refuses_default_storage_credentials() -> None:
    assert_refused("NEXUS_S3_SECRET_ACCESS_KEY", s3_secret_access_key="nexus-dev-secret-key-only")
    assert_refused("NEXUS_S3_ACCESS_KEY_ID", s3_access_key_id="nexus-dev-access-key")


@pytest.mark.parametrize(
    ("origins", "message"),
    [
        (["*"], "wildcards"),
        (["https://*.example.com"], "wildcards"),
        (["http://nexus.example.com"], "https://"),
        ([], "must list"),
    ],
)
def test_refuses_permissive_cors(origins: list[str], message: str) -> None:
    assert_refused(message, cors_origins=origins)


def test_refuses_plain_http_for_vector_store_and_storage() -> None:
    assert_refused("NEXUS_QDRANT_URL", qdrant_url="http://qdrant.example.com")
    assert_refused("NEXUS_S3_ENDPOINT_URL", s3_endpoint_url="http://storage.example.com")


def test_refusal_message_never_contains_secret_values() -> None:
    with pytest.raises(ValidationError) as info:
        prod(debug=True, qdrant_api_key="qdrant-dev-only")
    assert "qdrant-dev-only" not in str(info.value)
    assert STRONG not in str(info.value)


def test_development_allows_local_defaults() -> None:
    settings = make_settings(env="development", auth_mode="dev", docs_enabled=True)
    assert not settings.is_production


def test_cors_origins_parse_from_comma_separated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_CORS_ORIGINS", "http://a.test, http://b.test,")
    monkeypatch.setenv("NEXUS_DATABASE_URL", "postgresql+asyncpg://u:p@h/d")
    monkeypatch.setenv("NEXUS_QDRANT_URL", "http://q.test")
    monkeypatch.setenv("NEXUS_S3_BUCKET", "bucket")
    monkeypatch.setenv("NEXUS_S3_ACCESS_KEY_ID", "id")
    monkeypatch.setenv("NEXUS_S3_SECRET_ACCESS_KEY", "secret-value")
    settings = Settings(_env_file=None)
    assert settings.cors_origins == ["http://a.test", "http://b.test"]


def test_secret_values_include_every_credential() -> None:
    settings = prod()
    secrets = settings.secret_values()
    assert STRONG in secrets  # database password
    assert STRONG + "q" in secrets
    assert STRONG + "s" in secrets
    assert "AKIAEXAMPLEPROD" in secrets

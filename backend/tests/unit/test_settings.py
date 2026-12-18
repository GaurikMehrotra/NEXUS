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
    "auth_issuer": "https://project.supabase.co/auth/v1",
    "auth_jwks_url": "https://project.supabase.co/auth/v1/.well-known/jwks.json",
    "frontend_url": "https://nexus.example.com",
    "debug": False,
    "docs_enabled": False,
    "database_url": f"postgresql+asyncpg://nexus_api:{STRONG}@db.example.com:5432/postgres",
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


def test_refuses_plain_http_for_storage() -> None:
    assert_refused("NEXUS_S3_ENDPOINT_URL", s3_endpoint_url="http://storage.example.com")


def test_refusal_message_never_contains_secret_values() -> None:
    with pytest.raises(ValidationError) as info:
        prod(debug=True, s3_secret_access_key="nexus-dev-secret-key-only")
    assert "nexus-dev-secret-key-only" not in str(info.value)
    assert STRONG not in str(info.value)


def test_development_allows_local_defaults() -> None:
    settings = make_settings(env="development", auth_mode="dev", docs_enabled=True)
    assert not settings.is_production


def test_cors_origins_parse_from_comma_separated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_CORS_ORIGINS", "http://a.test, http://b.test,")
    monkeypatch.setenv("NEXUS_DATABASE_URL", "postgresql+asyncpg://u:p@h/d")
    monkeypatch.setenv("NEXUS_S3_BUCKET", "bucket")
    monkeypatch.setenv("NEXUS_S3_ACCESS_KEY_ID", "id")
    monkeypatch.setenv("NEXUS_S3_SECRET_ACCESS_KEY", "secret-value")
    settings = Settings(_env_file=None)
    assert settings.cors_origins == ["http://a.test", "http://b.test"]


def test_secret_values_include_every_credential() -> None:
    settings = prod()
    secrets = settings.secret_values()
    assert STRONG in secrets  # database password
    assert STRONG + "s" in secrets
    assert "AKIAEXAMPLEPROD" in secrets


def test_refuses_plain_http_jwks_url() -> None:
    assert_refused("NEXUS_AUTH_JWKS_URL", auth_jwks_url="http://project.supabase.co/jwks.json")


def test_refuses_plain_http_frontend_url() -> None:
    assert_refused("NEXUS_FRONTEND_URL", frontend_url="http://nexus.example.com")


def test_refuses_weak_hs256_secret_in_production() -> None:
    assert_refused(
        "NEXUS_AUTH_HS256_SECRET",
        auth_mode="hs256",
        auth_jwks_url=None,
        auth_hs256_secret="secret-dev-only-but-at-least-32-chars!!",
    )


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"auth_mode": "jwks"}, "NEXUS_AUTH_ISSUER"),
        ({"auth_mode": "jwks", "auth_issuer": "https://i"}, "NEXUS_AUTH_JWKS_URL"),
        ({"auth_mode": "hs256", "auth_issuer": "https://i"}, "NEXUS_AUTH_HS256_SECRET"),
        (
            {"auth_mode": "hs256", "auth_issuer": "https://i", "auth_hs256_secret": "short"},
            "at least 32",
        ),
    ],
)
def test_non_dev_auth_modes_need_their_settings_in_every_environment(
    overrides: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        make_settings(env="development", **overrides)


def test_hs256_secret_is_redacted_from_logs() -> None:
    secret = "hs256-secret-value-that-is-long-enough-1"
    settings = make_settings(auth_mode="hs256", auth_issuer="https://i", auth_hs256_secret=secret)
    assert secret in settings.secret_values()


SUPABASE_POOLER_URL = (
    "postgresql+asyncpg://nexus_api.abcdefghijklmnop:pw"
    "@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
)


def test_supabase_pooler_disables_prepared_statements() -> None:
    assert make_settings(database_url=SUPABASE_POOLER_URL).db_disable_prepared_statements


def test_explicit_prepared_statement_setting_wins_over_pooler_detection() -> None:
    settings = make_settings(database_url=SUPABASE_POOLER_URL, db_disable_prepared_statements=False)
    assert not settings.db_disable_prepared_statements


def test_other_hosts_keep_prepared_statements() -> None:
    assert not make_settings().db_disable_prepared_statements


def test_s3_values_pasted_with_whitespace_are_cleaned() -> None:
    settings = make_settings(
        s3_access_key_id=" abc123\n",
        s3_secret_access_key="secret-value-xyz\r\n",
        s3_bucket=" my-bucket ",
        s3_region="ap-southeast-1\n",
    )
    assert settings.s3_access_key_id.get_secret_value() == "abc123"
    assert settings.s3_secret_access_key.get_secret_value() == "secret-value-xyz"
    assert settings.s3_bucket == "my-bucket"
    assert settings.s3_region == "ap-southeast-1"


def test_database_urls_pasted_with_whitespace_are_trimmed() -> None:
    settings = make_settings(
        database_url=SUPABASE_POOLER_URL + "\r\n",
        worker_database_url=" " + SUPABASE_POOLER_URL + " ",
    )
    assert settings.database_url.get_secret_value() == SUPABASE_POOLER_URL
    assert settings.worker_database_url is not None
    assert settings.worker_database_url.get_secret_value() == SUPABASE_POOLER_URL
    assert settings.db_disable_prepared_statements

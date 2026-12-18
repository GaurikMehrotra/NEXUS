"""Application settings, loaded from environment variables prefixed with ``NEXUS_``.

Production safety rules are enforced at load time: the process refuses to start
in production with development auth, debug mode, interactive API docs,
missing or development-default secrets, or permissive CORS.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Credentials used by infrastructure/docker-compose.yml and .env.example.
# None of these may be configured in production.
DEV_DEFAULT_SECRETS: frozenset[str] = frozenset(
    {
        "postgres-dev-only",
        "migrator-dev-only",
        "api-dev-only",
        "jobs-dev-only",
        "nexus-dev-access-key",
        "nexus-dev-secret-key-only",
        "change-me",
        "changeme",
        "password",
        "secret",
    }
)
MIN_SECRET_LENGTH = 16


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class AuthMode(StrEnum):
    DEV = "dev"  # local signer; development and test only (ADR-006)
    JWKS = "jwks"  # asymmetric tokens verified with the provider's published keys
    HS256 = "hs256"  # legacy shared-secret tokens (e.g. older Supabase projects)


MIN_HS256_SECRET_LENGTH = 32


def _package_version() -> str:
    try:
        return version("nexus-backend")
    except PackageNotFoundError:  # pragma: no cover - only when running from a bare checkout
        return "0.0.0"


# The only model each embedding provider may use, with its vector size (owner-approved).
EMBEDDING_SPECS: dict[str, tuple[str, int]] = {
    "local": ("BAAI/bge-small-en-v1.5", 384),
    "gemini": ("gemini-embedding-001", 768),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=(".env", "../.env"),  # backend/.env or repository-root .env
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    env: Environment = Environment.DEVELOPMENT
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    docs_enabled: bool = True
    auth_mode: AuthMode = AuthMode.DEV

    app_version: str = Field(default_factory=_package_version)
    git_sha: str = "unknown"

    # Database: the API connects as a member of nexus_app (never the migrator).
    database_url: SecretStr
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    # Required behind connection poolers, including Supabase's Supavisor (ports 5432 and
    # 6543). When not set explicitly, it is turned on for Supabase pooler hosts.
    db_disable_prepared_statements: bool = False

    s3_endpoint_url: AnyHttpUrl | None = None
    s3_region: str = "us-east-1"
    s3_bucket: str = Field(min_length=3, max_length=63)
    s3_access_key_id: SecretStr
    s3_secret_access_key: SecretStr
    s3_addressing_style: Literal["path", "virtual"] = "path"

    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    health_check_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    # Authentication (ADR-006). Only `sub` and `email` are taken from tokens.
    auth_issuer: str | None = None
    auth_audience: str = "authenticated"
    auth_jwks_url: AnyHttpUrl | None = None
    auth_hs256_secret: SecretStr | None = None
    auth_clock_skew_seconds: int = Field(default=30, ge=0, le=60)
    auth_jwks_cache_seconds: int = Field(default=600, ge=30, le=86_400)

    # Organizations and invitations.
    frontend_url: AnyHttpUrl = AnyHttpUrl("http://localhost:3000")
    invitation_ttl_hours: int = Field(default=72, ge=1, le=168)
    invitations_per_org_per_hour: int = Field(default=50, ge=1, le=10_000)
    max_organizations_per_user: int = Field(default=20, ge=1, le=1_000)

    # Documents (Phase 3). Downloads use signed URLs of at most five minutes (AZ-19).
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1024, le=500 * 1024 * 1024)
    download_url_ttl_seconds: int = Field(default=300, ge=1, le=300)

    # Background jobs and ingestion (Phase 4, ADR-005). The worker connects as a member of
    # nexus_worker: it claims jobs across organizations, then sets the organization per job.
    worker_database_url: SecretStr | None = None
    worker_inprocess: bool = False
    worker_lease_seconds: int = Field(default=120, ge=10, le=3_600)
    worker_poll_interval_seconds: float = Field(default=2.0, gt=0, le=60)
    job_retry_base_seconds: float = Field(default=5.0, ge=0, le=600)
    job_retry_max_seconds: float = Field(default=3_600.0, ge=0, le=86_400)
    drain_token: SecretStr | None = None
    # Structure-aware chunking (token counts use the BM25 analyzer).
    chunk_target_tokens: int = Field(default=220, ge=20, le=2_000)
    chunk_max_tokens: int = Field(default=400, ge=40, le=4_000)
    chunk_overlap_tokens: int = Field(default=30, ge=0, le=500)
    # Retrieval defaults (admins may override per request within validated ranges).
    retrieval_k1: float = Field(default=1.2, ge=0.0, le=3.0)
    retrieval_b: float = Field(default=0.75, ge=0.0, le=1.0)
    retrieval_candidates: int = Field(default=50, ge=1, le=200)
    retrieval_rrf_k: int = Field(default=60, ge=1, le=1000)
    # Extraction limits: hostile or enormous files fail with a safe code, not an OOM.
    max_extracted_chars: int = Field(default=5_000_000, ge=1_000, le=100_000_000)
    max_pdf_pages: int = Field(default=2_000, ge=1, le=100_000)
    # Dense retrieval. "local" (default): BAAI/bge-small-en-v1.5 on CPU via FastEmbed, from a
    # pinned, checksum-verified model cache. "gemini": optional, paid-tier only. "none":
    # keywords only (versions end partially_processed). Each provider has exactly one
    # supported model and dimension count (EMBEDDING_SPECS); anything else is refused.
    embedding_provider: Literal["none", "local", "gemini"] = "local"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimensions: int = Field(default=384, ge=8, le=8_192)
    # ONNX inference batch. 1 measured fastest and smallest on CPU (no padding to the longest
    # text in a batch): peak RSS 454 MB vs 1,070 MB at 32 (docs/free-tier-constraints.md).
    embedding_batch_size: int = Field(default=1, ge=1, le=256)
    embedding_cache_dir: str = "models"
    embedding_threads: int | None = Field(default=None, ge=1, le=64)
    # Gemini embeddings: never the unpaid tier for confidential content, so the operator must
    # state that the key belongs to a paid (billing-enabled) project.
    gemini_embedding_api_key: SecretStr | None = None
    gemini_embedding_paid_tier: bool = False
    gemini_embedding_base_url: AnyHttpUrl | None = None
    gemini_embedding_timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    gemini_embedding_max_retries: int = Field(default=4, ge=0, le=8)
    gemini_embedding_requests_per_minute: int = Field(default=60, ge=1, le=10_000)
    # Answer generation (Phase 6). "none" -> evidence-only answers (ADR-009).
    generator_provider: Literal["none", "gemini", "openai_compatible"] = "none"
    generator_model: str | None = None
    generator_base_url: AnyHttpUrl | None = None
    generator_api_key: SecretStr | None = None
    generator_timeout_seconds: float = Field(default=60.0, ge=1.0, le=600.0)
    generator_max_output_tokens: int = Field(default=1024, ge=64, le=8192)
    # Estimated prices in USD per million tokens (0 for free or local models).
    generator_price_input_per_mtok: float = Field(default=0.0, ge=0.0)
    generator_price_output_per_mtok: float = Field(default=0.0, ge=0.0)
    # Abuse controls (0 disables). Rate limits are per user per minute; budgets per UTC day.
    rate_limit_search_per_minute: int = Field(default=60, ge=0)
    rate_limit_ask_per_minute: int = Field(default=20, ge=0)
    budget_questions_per_user_per_day: int = Field(default=200, ge=0)
    budget_generation_tokens_per_org_per_day: int = Field(default=2_000_000, ge=0)
    # Answering policy (ADR-009).
    answer_top_k: int = Field(default=6, ge=1, le=20)
    answer_min_supporting_passages: int = Field(default=1, ge=1, le=10)
    answer_min_bm25_score: float = Field(default=0.1, ge=0.0)
    answer_max_dropped_ratio: float = Field(default=0.3, ge=0.0, le=1.0)

    @field_validator("database_url", "worker_database_url", mode="before")
    @classmethod
    def _strip_url(cls, value: object) -> object:
        # A space or line break pasted after ".../postgres" becomes part of the database
        # name, and PostgreSQL answers "database does not exist" (SQLSTATE 3D000).
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator(
        "s3_access_key_id", "s3_secret_access_key", "s3_bucket", "s3_region", mode="before"
    )
    @classmethod
    def _strip_whitespace(cls, value: object) -> object:
        # Keys, bucket names and regions never contain whitespace; a value pasted into a
        # dashboard with a stray space or line break would otherwise break every request.
        if isinstance(value, str):
            return "".join(value.split())
        return value

    @model_validator(mode="before")
    @classmethod
    def _pooler_disables_prepared_statements(cls, data: object) -> object:
        if isinstance(data, dict) and "db_disable_prepared_statements" not in data:
            url = data.get("database_url")
            if isinstance(url, SecretStr):
                url = url.get_secret_value()
            if isinstance(url, str):
                host = urlsplit(url.strip()).hostname or ""
                if host.endswith(".pooler.supabase.com"):
                    return {**data, "db_disable_prepared_statements": True}
        return data

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.env is Environment.PRODUCTION

    def secret_values(self) -> list[str]:
        """Every configured secret value, for log redaction."""
        secrets: list[str] = []
        for value in (
            self.auth_hs256_secret,
            self.s3_access_key_id,
            self.s3_secret_access_key,
            self.drain_token,
            self.generator_api_key,
            self.gemini_embedding_api_key,
        ):
            if value is not None and value.get_secret_value():
                secrets.append(value.get_secret_value())
        for url in (self.database_url, self.worker_database_url):
            password = urlsplit(url.get_secret_value()).password if url else None
            if password:
                secrets.append(password)
        return secrets

    @model_validator(mode="after")
    def _check_ingestion_configuration(self) -> Settings:
        if self.chunk_overlap_tokens >= self.chunk_target_tokens:
            raise ValueError("chunk_overlap_tokens must be smaller than chunk_target_tokens")
        if self.chunk_max_tokens < self.chunk_target_tokens:
            raise ValueError("chunk_max_tokens must not be smaller than chunk_target_tokens")
        if self.worker_inprocess and self.worker_database_url is None:
            raise ValueError("worker_inprocess requires NEXUS_WORKER_DATABASE_URL")
        if self.generator_provider != "none" and not self.generator_model:
            raise ValueError("a generator provider requires generator_model")
        if self.generator_provider == "openai_compatible" and self.generator_base_url is None:
            raise ValueError("openai_compatible generator requires generator_base_url")
        if self.generator_provider == "gemini" and self.generator_api_key is None:
            raise ValueError("the gemini generator requires generator_api_key")
        if self.embedding_provider != "none":
            model, dimensions = EMBEDDING_SPECS[self.embedding_provider]
            if (self.embedding_model, self.embedding_dimensions) != (model, dimensions):
                raise ValueError(
                    f"embedding provider {self.embedding_provider!r} supports only "
                    f"NEXUS_EMBEDDING_MODEL={model} with NEXUS_EMBEDDING_DIMENSIONS={dimensions}"
                )
        if self.embedding_provider == "gemini":
            if self.gemini_embedding_api_key is None:
                raise ValueError("the gemini embedding provider requires gemini_embedding_api_key")
            if not self.gemini_embedding_paid_tier:
                raise ValueError(
                    "the gemini embedding provider requires NEXUS_GEMINI_EMBEDDING_PAID_TIER=true: "
                    "document text must never be sent to Google's unpaid tier"
                )
        return self

    @model_validator(mode="after")
    def _check_auth_configuration(self) -> Settings:
        problems = auth_configuration_problems(self)
        if problems:
            raise ValueError("invalid authentication settings: " + "; ".join(problems))
        return self

    @model_validator(mode="after")
    def _enforce_production_rules(self) -> Settings:
        if not self.is_production:
            return self
        violations = production_violations(self)
        if violations:
            # Messages name settings, never values.
            raise ValueError("refusing to start in production: " + "; ".join(sorted(violations)))
        return self


def _is_weak(secret: str | None) -> bool:
    if not secret:
        return True
    return (
        secret.lower() in DEV_DEFAULT_SECRETS
        or "dev-only" in secret.lower()
        or len(secret) < MIN_SECRET_LENGTH
    )


def auth_configuration_problems(settings: Settings) -> list[str]:
    """Settings a verifier needs, checked in every environment."""
    problems: list[str] = []
    if settings.auth_mode is AuthMode.DEV:
        return problems
    if not settings.auth_issuer:
        problems.append("NEXUS_AUTH_ISSUER is required")
    if not settings.auth_audience:
        problems.append("NEXUS_AUTH_AUDIENCE is required")
    if settings.auth_mode is AuthMode.JWKS and settings.auth_jwks_url is None:
        problems.append("NEXUS_AUTH_JWKS_URL is required when NEXUS_AUTH_MODE=jwks")
    if settings.auth_mode is AuthMode.HS256:
        secret = settings.auth_hs256_secret
        if secret is None or len(secret.get_secret_value()) < MIN_HS256_SECRET_LENGTH:
            problems.append(
                "NEXUS_AUTH_HS256_SECRET must be at least "
                f"{MIN_HS256_SECRET_LENGTH} characters when NEXUS_AUTH_MODE=hs256"
            )
    return problems


def production_violations(settings: Settings) -> list[str]:
    violations: list[str] = []
    if settings.auth_mode is AuthMode.DEV:
        violations.append("NEXUS_AUTH_MODE must not be 'dev'")
    if settings.auth_jwks_url is not None and settings.auth_jwks_url.scheme != "https":
        violations.append("NEXUS_AUTH_JWKS_URL must use https:// in production")
    if settings.auth_hs256_secret is not None and _is_weak(
        settings.auth_hs256_secret.get_secret_value()
    ):
        violations.append("NEXUS_AUTH_HS256_SECRET is too short or a development default")
    if settings.frontend_url.scheme != "https":
        violations.append("NEXUS_FRONTEND_URL must use https:// in production")
    if settings.debug:
        violations.append("NEXUS_DEBUG must be false")
    if settings.docs_enabled:
        violations.append("NEXUS_DOCS_ENABLED must be false")

    if _is_weak(urlsplit(settings.database_url.get_secret_value()).password):
        violations.append(
            "NEXUS_DATABASE_URL password is missing, too short or a development default"
        )
    if settings.worker_database_url is not None and _is_weak(
        urlsplit(settings.worker_database_url.get_secret_value()).password
    ):
        violations.append(
            "NEXUS_WORKER_DATABASE_URL password is missing, too short or a development default"
        )
    if settings.drain_token is not None and _is_weak(settings.drain_token.get_secret_value()):
        violations.append("NEXUS_DRAIN_TOKEN is too short or a development default")
    if _is_weak(settings.s3_secret_access_key.get_secret_value()):
        violations.append(
            "NEXUS_S3_SECRET_ACCESS_KEY is missing, too short or a development default"
        )
    if settings.s3_access_key_id.get_secret_value().lower() in DEV_DEFAULT_SECRETS:
        violations.append("NEXUS_S3_ACCESS_KEY_ID is a development default")

    if settings.s3_endpoint_url is not None and settings.s3_endpoint_url.scheme != "https":
        violations.append("NEXUS_S3_ENDPOINT_URL must use https:// in production")

    if not settings.cors_origins:
        violations.append("NEXUS_CORS_ORIGINS must list the frontend origin(s)")
    for origin in settings.cors_origins:
        if origin == "*" or "*" in origin:
            violations.append("NEXUS_CORS_ORIGINS must not contain wildcards")
        elif not origin.startswith("https://"):
            violations.append("NEXUS_CORS_ORIGINS must use https:// in production")
    return violations


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # values come from the environment

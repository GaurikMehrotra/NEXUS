"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.errors import register_error_handlers
from app.core.logging import configure_logging, get_logger
from app.core.request_context import RequestContextMiddleware
from app.core.settings import Settings, get_settings
from app.db.engine import SessionFactory, create_engine, create_session_factory
from app.health import router as health
from app.health.checks import Check, database_check, expected_schema_heads
from app.providers.storage import ObjectStorage, S3Storage
from app.providers.vector_store import QdrantVectorStore, VectorStore

API_PREFIX = "/api/v1"
_log = get_logger("nexus.app")


@dataclass(frozen=True)
class Resources:
    settings: Settings
    engine: AsyncEngine
    sessions: SessionFactory
    vector_store: VectorStore
    storage: ObjectStorage
    checks: dict[str, Check]


def build_resources(settings: Settings) -> Resources:
    engine = create_engine(settings)
    vector_store = QdrantVectorStore(settings)
    storage = S3Storage(settings)
    return Resources(
        settings=settings,
        engine=engine,
        sessions=create_session_factory(engine),
        vector_store=vector_store,
        storage=storage,
        checks={
            "database": database_check(engine, expected_schema_heads()),
            "vector_store": vector_store.check,
            "object_storage": storage.check,
        },
    )


async def close_resources(resources: Resources) -> None:
    await resources.vector_store.close()
    await resources.storage.close()
    await resources.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.secret_values())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resources = build_resources(settings)
        app.state.resources = resources
        _log.info(
            "startup",
            environment=settings.env.value,
            version=settings.app_version,
            git_sha=settings.git_sha,
        )
        try:
            yield
        finally:
            await close_resources(resources)
            _log.info("shutdown")

    docs = settings.docs_enabled and not settings.is_production
    app = FastAPI(
        title="NEXUS API",
        version=settings.app_version,
        debug=False,  # never render tracebacks to clients, even when NEXUS_DEBUG is set
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs" if docs else None,
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
    )
    register_error_handlers(app)

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health.router)
    app.include_router(api)

    # Order: the request-context middleware is outermost so every response,
    # including CORS preflights and unhandled errors, carries a request ID.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # bearer tokens, not cookies
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "If-Match",
            "X-Request-ID",
        ],
        expose_headers=["X-Request-ID", "ETag", "Retry-After"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)
    return app

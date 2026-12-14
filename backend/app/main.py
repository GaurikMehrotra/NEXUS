"""FastAPI application factory."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncEngine

from app.access import router as access
from app.admin import router as admin
from app.answering import router as answering
from app.answering.generator import Generator, build_generator
from app.auth.dependencies import Provisioner
from app.auth.verification import AuthVerifier, build_verifier
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging, get_logger
from app.core.request_context import RequestContextMiddleware
from app.core.settings import AuthMode, Environment, Settings, get_settings
from app.db.engine import SessionFactory, create_engine, create_session_factory
from app.documents import router as documents
from app.documents.limits import UploadSizeLimit
from app.evaluation import router as evaluation
from app.health import router as health
from app.health.checks import Check, database_check, expected_schema_heads
from app.identity import router as identity
from app.ingestion import router as ingestion
from app.ingestion.embedding import Embedder, build_embedder
from app.ingestion.vectors import ChunkVectors, VectorIdentityError
from app.insights import router as insights
from app.jobs.runtime import build_worker
from app.orgs import router as orgs
from app.providers.storage import ObjectStorage, S3Storage
from app.providers.vector_store import QdrantVectorStore, VectorStore
from app.retrieval import router as retrieval
from app.retrieval.rerank import Reranker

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
    auth: AuthVerifier
    provisioner: Provisioner
    embedder: Embedder | None = None
    reranker: Reranker | None = None
    chunk_vectors: ChunkVectors | None = None
    generator: Generator | None = None


def build_resources(settings: Settings) -> Resources:
    engine = create_engine(settings)
    vector_store = QdrantVectorStore(settings)
    storage = S3Storage(settings)
    sessions = create_session_factory(engine)
    embedder = build_embedder(settings)
    return Resources(
        settings=settings,
        engine=engine,
        sessions=sessions,
        vector_store=vector_store,
        storage=storage,
        checks={
            "database": database_check(engine, expected_schema_heads()),
            "vector_store": vector_store.check,
            "object_storage": storage.check,
        },
        auth=build_verifier(settings),
        provisioner=Provisioner(sessions),
        embedder=embedder,
        chunk_vectors=ChunkVectors(
            vector_store.client, settings.qdrant_collection, embedder.identity if embedder else None
        ),
        generator=build_generator(settings),
    )


async def close_resources(resources: Resources) -> None:
    await resources.auth.close()
    await resources.vector_store.close()
    await resources.storage.close()
    await resources.engine.dispose()


async def _check_vector_identity(resources: Resources) -> None:
    """Refuse to start if the model's Qdrant collection belongs to another model (ADR-011).
    An unreachable Qdrant is not fatal here: health reports it and writes re-check later."""
    vectors = resources.chunk_vectors
    if vectors is None or vectors.identity is None:
        return
    try:
        await vectors.validate()
    except VectorIdentityError:
        await close_resources(resources)
        raise
    except Exception as error:  # noqa: BLE001 - dependency down at startup
        _log.warning("vector_identity_unchecked", error=type(error).__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.secret_values())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resources = build_resources(settings)
        app.state.resources = resources
        await _check_vector_identity(resources)
        _log.info(
            "startup",
            environment=settings.env.value,
            version=settings.app_version,
            git_sha=settings.git_sha,
        )
        stop = asyncio.Event()
        worker_task: asyncio.Task[None] | None = None
        if settings.worker_database_url is not None and (
            settings.worker_inprocess or settings.drain_token is not None
        ):
            # One model in memory: the in-process worker shares the API's embedder.
            runtime = build_worker(
                settings,
                storage=resources.storage,
                embedder=resources.embedder,
                use_configured_embedder=False,
            )
            app.state.worker_runtime = runtime
            if settings.worker_inprocess:
                worker_task = asyncio.create_task(runtime.worker.run_forever(stop))
        try:
            yield
        finally:
            stop.set()
            if worker_task is not None:
                await worker_task
            if hasattr(app.state, "worker_runtime"):
                await app.state.worker_runtime.close()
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
    app.add_middleware(UploadSizeLimit, max_file_bytes=settings.max_upload_bytes)

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health.router)
    api.include_router(identity.router)
    api.include_router(orgs.router)
    api.include_router(documents.router)
    api.include_router(access.router)
    api.include_router(ingestion.router)
    api.include_router(retrieval.router)
    api.include_router(evaluation.router)
    api.include_router(answering.router)
    api.include_router(admin.router)
    api.include_router(insights.router)
    api.include_router(ingestion.internal_router)
    if settings.auth_mode is AuthMode.DEV and settings.env in (
        Environment.DEVELOPMENT,
        Environment.TEST,
    ):
        api.include_router(identity.dev_router)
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

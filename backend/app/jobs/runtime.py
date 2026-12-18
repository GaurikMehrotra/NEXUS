"""Builds a worker with the real handlers and runs it (in-process, standalone, or one drain).

The worker connects with its own database role (``nexus_worker``): it may claim jobs across
organizations, but every handler runs inside a transaction scoped to the job's organization
(row-level security), so a bug cannot read or write another tenant's rows.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
from dataclasses import dataclass
from functools import partial

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.logging import configure_logging, get_logger
from app.core.settings import Settings, get_settings
from app.db.engine import SessionFactory, create_session_factory
from app.ingestion.embedding import Embedder, build_embedder
from app.ingestion.pipeline import IngestDeps, ingest_version
from app.ingestion.purge import purge_document
from app.ingestion.reembed import embed_version
from app.ingestion.vectors import ChunkVectors
from app.jobs.queue import JobQueue
from app.jobs.worker import JobContext, Worker
from app.providers.storage import ObjectStorage, S3Storage
from app.providers.vector_store import QdrantVectorStore

_log = get_logger("nexus.worker")


@dataclass
class WorkerRuntime:
    worker: Worker
    engine: AsyncEngine
    sessions: SessionFactory
    _closers: list  # type: ignore[type-arg]

    async def close(self) -> None:
        for closer in self._closers:
            with contextlib.suppress(Exception):
                await closer()
        await self.engine.dispose()


def build_worker(
    settings: Settings,
    *,
    storage: ObjectStorage | None = None,
    vector_store: QdrantVectorStore | None = None,
    embedder: Embedder | None = None,
    use_configured_embedder: bool = True,
    worker_id: str | None = None,
) -> WorkerRuntime:
    if settings.worker_database_url is None:
        raise RuntimeError("NEXUS_WORKER_DATABASE_URL is required to run the worker")
    engine = create_async_engine(
        settings.worker_database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        connect_args={"server_settings": {"application_name": "nexus-worker"}},
    )
    sessions = create_session_factory(engine)
    closers = []
    if storage is None:
        storage = S3Storage(settings)
        closers.append(storage.close)
    if vector_store is None:
        vector_store = QdrantVectorStore(settings)
        closers.append(vector_store.close)
    if embedder is None and use_configured_embedder:
        embedder = build_embedder(settings)
    vectors = ChunkVectors(
        vector_store.client, settings.qdrant_collection, embedder.identity if embedder else None
    )
    deps = IngestDeps(settings=settings, storage=storage, vectors=vectors, embedder=embedder)

    async def purge(ctx: JobContext) -> None:
        await purge_document(ctx, storage, vectors)

    queue = JobQueue(
        sessions,
        retry_base_seconds=settings.job_retry_base_seconds,
        retry_max_seconds=settings.job_retry_max_seconds,
    )
    worker = Worker(
        queue,
        sessions,
        {
            "ingest_version": partial(ingest_version, deps=deps),
            "reindex_version": partial(ingest_version, deps=deps),
            "embed_version": partial(embed_version, deps=deps),
            "purge_document": purge,
        },
        worker_id=worker_id,
        lease_seconds=settings.worker_lease_seconds,
        poll_interval=settings.worker_poll_interval_seconds,
    )
    return WorkerRuntime(worker, engine, sessions, closers)


async def run_standalone(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.secret_values())
    runtime = build_worker(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    _log.info("worker_started", worker_id=runtime.worker.worker_id)
    try:
        await runtime.worker.run_forever(stop)
    finally:
        await runtime.close()
        _log.info("worker_stopped")

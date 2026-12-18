"""Helpers for pipeline tests: a worker on the real services and a deterministic embedder."""

from __future__ import annotations

import hashlib
import io
import math
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from docx import Document as DocxDocument
from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ingestion.analyzer import analyze
from app.ingestion.embedding import EmbeddingError, EmbeddingIdentity
from app.jobs.runtime import WorkerRuntime, build_worker
from tests.conftest import TEST_WORKER_DB, make_settings
from tests.integration.harness import World, as_superuser

DIMENSIONS = 16


class FakeEmbedder:
    """Deterministic bag-of-words hashing embedder. Test double only: never used in the app."""

    def __init__(self, name: str = "test-hash-embedder-v1") -> None:
        self.identity = EmbeddingIdentity("test", name, "fixed", DIMENSIONS)
        self.calls = 0
        self.query_calls = 0
        self.fail_times = 0
        self.fail_queries = False

    @property
    def model_id(self) -> str:
        return self.identity.model

    @property
    def dimensions(self) -> int:
        return self.identity.dimensions

    def _vectors(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * DIMENSIONS
            for token in analyze(text):
                vector[int(hashlib.md5(token.encode()).hexdigest(), 16) % DIMENSIONS] += 1.0  # noqa: S324
            norm = math.sqrt(sum(v * v for v in vector)) or 1.0
            vectors.append([v / norm for v in vector])
        return vectors

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail_times > 0:
            self.fail_times -= 1
            raise EmbeddingError("embedding backend unavailable")
        return self._vectors(texts)

    async def embed_query(self, text: str) -> list[float]:
        self.query_calls += 1
        if self.fail_queries:
            raise EmbeddingError("embedding backend unavailable")
        return self._vectors([text])[0]


def md_bytes(title: str = "Leave policy", body: str | None = None) -> bytes:
    body = body or "Employees accrue leave every month. Unused days carry over. " * 3
    return f"# {title}\n\n{body}\n\n## Parental\n\nSixteen weeks of parental leave.\n".encode()


def docx_content() -> bytes:
    document = DocxDocument()
    document.add_heading("Handbook", level=1)
    document.add_paragraph("Welcome to the company handbook.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


async def reset_jobs(engine: AsyncEngine) -> None:
    """Park leftovers of earlier tests so a worker only sees this test's jobs."""
    await as_superuser(
        engine,
        "UPDATE nexus.jobs SET status = 'dead', lease_owner = NULL "
        "WHERE status IN ('queued', 'running')",
    )


class Pipeline:
    """A worker bound to the real database role, storage and Qdrant."""

    def __init__(
        self, world: World, runtime: WorkerRuntime, embedder: FakeEmbedder | None, collection: str
    ) -> None:
        self.world = world
        self.runtime = runtime
        self.embedder = embedder
        self.collection = collection
        self.prefix = collection
        self.qdrant: AsyncQdrantClient = world.app.state.resources.vector_store.client

    async def drain(self, limit: int = 50) -> int:
        return await self.runtime.worker.drain(limit)

    async def points(self, **match: str) -> list[Any]:
        from qdrant_client import models

        if not await self.qdrant.collection_exists(self.collection):
            return []
        flt = models.Filter(
            must=[
                models.FieldCondition(key=k, match=models.MatchValue(value=v))
                for k, v in match.items()
            ]
        )
        found, _ = await self.qdrant.scroll(
            self.collection, scroll_filter=flt, limit=1000, with_payload=True
        )
        return found


async def make_pipeline(
    world: World, engine: AsyncEngine, *, embedder: FakeEmbedder | None, **settings: Any
) -> AsyncIterator[Pipeline]:
    await reset_jobs(engine)
    prefix = f"nexus_test_{uuid.uuid4().hex[:8]}"
    collection = f"{prefix}_{embedder.identity.collection_suffix}" if embedder else prefix
    config = make_settings(
        worker_database_url=TEST_WORKER_DB,
        qdrant_collection=prefix,
        job_retry_base_seconds=0,
        job_retry_max_seconds=0,
        worker_lease_seconds=30,
        **settings,
    )
    resources = world.app.state.resources
    runtime = build_worker(
        config,
        storage=resources.storage,
        vector_store=resources.vector_store,
        embedder=embedder,
        use_configured_embedder=False,
    )
    pipeline = Pipeline(world, runtime, embedder, collection)
    pipeline.prefix = prefix
    try:
        yield pipeline
    finally:
        for c in (await pipeline.qdrant.get_collections()).collections:
            if c.name == prefix or c.name.startswith(f"{prefix}_"):
                await pipeline.qdrant.delete_collection(c.name)
        await runtime.close()


@pytest.fixture
async def keyword_only(world: World, superuser_engine: AsyncEngine) -> AsyncIterator[Pipeline]:
    async for pipeline in make_pipeline(world, superuser_engine, embedder=None):
        yield pipeline


@pytest.fixture
async def pipeline(world: World, superuser_engine: AsyncEngine) -> AsyncIterator[Pipeline]:
    async for p in make_pipeline(world, superuser_engine, embedder=FakeEmbedder()):
        yield p

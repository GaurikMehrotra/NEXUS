"""Helpers for pipeline tests: a worker on the real services and a deterministic embedder."""

from __future__ import annotations

import hashlib
import io
import math
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

import pytest
from docx import Document as DocxDocument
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


@dataclass(frozen=True)
class StoredVector:
    """A row of ``nexus.chunk_embeddings``: the chunk id and the ids stored with it."""

    id: str
    embedding_key: str
    payload: dict[str, str]


VECTOR_FILTERS = {"version_id", "document_id", "org_id", "embedding_key"}


class Pipeline:
    """A worker bound to the real database roles and storage; vectors live in PostgreSQL."""

    def __init__(
        self,
        world: World,
        runtime: WorkerRuntime,
        embedder: FakeEmbedder | None,
        engine: AsyncEngine,
    ) -> None:
        self.world = world
        self.runtime = runtime
        self.embedder = embedder
        self.engine = engine

    async def drain(self, limit: int = 50) -> int:
        return await self.runtime.worker.drain(limit)

    async def vectors(self, *, any_model: bool = False, **match: str) -> list[StoredVector]:
        """Stored vectors matching ``match`` (read as the superuser, bypassing RLS); only this
        pipeline's model unless ``any_model``."""
        if not match or not set(match) <= VECTOR_FILTERS:
            raise ValueError(f"filter by some of {sorted(VECTOR_FILTERS)}")
        conditions = [f"{name}::text = :{name}" for name in match]
        if not any_model and "embedding_key" not in match:
            if self.embedder is None:
                conditions.append("false")
            else:
                conditions.append("embedding_key = :pipeline_key")
                match = {**match, "pipeline_key": self.embedder.identity.key}
        rows = await as_superuser(
            self.engine,
            "SELECT chunk_id, embedding_key, org_id, document_id, version_id "
            "FROM nexus.chunk_embeddings WHERE " + " AND ".join(conditions),
            **match,
        )
        return [
            StoredVector(
                str(r.chunk_id),
                r.embedding_key,
                {
                    "org_id": str(r.org_id),
                    "document_id": str(r.document_id),
                    "version_id": str(r.version_id),
                },
            )
            for r in rows
        ]

    async def points(self, **match: str) -> list[StoredVector]:
        """This pipeline's model's vectors (any model for a keyword-only pipeline)."""
        return await self.vectors(any_model=self.embedder is None, **match)


async def make_pipeline(
    world: World, engine: AsyncEngine, *, embedder: FakeEmbedder | None, **settings: Any
) -> AsyncIterator[Pipeline]:
    await reset_jobs(engine)
    config = make_settings(
        worker_database_url=TEST_WORKER_DB,
        job_retry_base_seconds=0,
        job_retry_max_seconds=0,
        worker_lease_seconds=30,
        **settings,
    )
    resources = world.app.state.resources
    runtime = build_worker(
        config,
        storage=resources.storage,
        embedder=embedder,
        use_configured_embedder=False,
    )
    pipeline = Pipeline(world, runtime, embedder, engine)
    try:
        yield pipeline
    finally:
        await runtime.close()


@pytest.fixture
async def keyword_only(world: World, superuser_engine: AsyncEngine) -> AsyncIterator[Pipeline]:
    async for pipeline in make_pipeline(world, superuser_engine, embedder=None):
        yield pipeline


@pytest.fixture
async def pipeline(world: World, superuser_engine: AsyncEngine) -> AsyncIterator[Pipeline]:
    async for p in make_pipeline(world, superuser_engine, embedder=FakeEmbedder()):
        yield p

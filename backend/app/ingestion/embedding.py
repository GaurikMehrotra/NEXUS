"""Embedding providers (ADR-010, ADR-011).

Two approved providers, each with exactly one model:

- ``local`` (default): ``BAAI/bge-small-en-v1.5``, 384 dimensions, CPU inference through
  FastEmbed/ONNX Runtime from a pinned, checksum-verified cache (``model_files``). No text
  leaves the NEXUS environment.
- ``gemini`` (optional): ``gemini-embedding-001`` at 768 dimensions, paid tier only.

Documents and queries are embedded through separate methods because models format them
differently (BGE prefixes retrieval queries with an instruction; Gemini uses task types).
Every vector is checked for count, dimension and finite values before it is used.

Vectors from different models are never comparable, even with equal dimensions: every
provider has an ``EmbeddingIdentity`` that names its Qdrant collection and is stored with
each embedded version (ADR-011).
"""

from __future__ import annotations

import asyncio
import math
import random
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import anyio
import httpx
import structlog

from app.core.settings import EMBEDDING_SPECS, Settings
from app.ingestion.model_files import BGE_SMALL, ModelFilesError, verify

_log = structlog.get_logger("nexus.embedding")

# Bump when the text sent to a provider for *documents* changes (prefixes, normalization):
# vectors made under another version are not comparable and need re-embedding.
DOCUMENT_FORMAT_VERSION = 1
# BAAI's documented instruction for short retrieval queries with bge-*-v1.5; documents take
# no instruction (https://huggingface.co/BAAI/bge-small-en-v1.5).
BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
GEMINI_BATCH_LIMIT = 100  # batchEmbedContents accepts at most 100 requests
BGE_MAX_TOKENS = 512  # longer inputs are truncated by the model (tokens beyond are not seen)


class EmbeddingError(RuntimeError):
    """The provider failed or returned unusable vectors (retryable unless stated)."""


class EmbeddingConfigurationError(RuntimeError):
    """The configured provider cannot start (missing model files, bad settings)."""


@dataclass(frozen=True)
class EmbeddingIdentity:
    provider: str
    model: str
    revision: str
    dimensions: int
    format_version: int = DOCUMENT_FORMAT_VERSION

    @property
    def key(self) -> str:
        """Stable identity string stored with every embedded version."""
        return (
            f"{self.provider}:{self.model}@{self.revision}:{self.dimensions}:v{self.format_version}"
        )

    @property
    def collection_suffix(self) -> str:
        names = {"BAAI/bge-small-en-v1.5": "bge_small", "gemini-embedding-001": "gemini"}
        base = names.get(self.model) or "".join(
            c if c.isalnum() else "_" for c in self.model.lower()
        )
        suffix = f"{base}_{self.dimensions}"
        return suffix if self.format_version == 1 else f"{suffix}_v{self.format_version}"

    def as_metadata(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "revision": self.revision,
            "dimensions": self.dimensions,
            "format_version": self.format_version,
            "key": self.key,
        }


class Embedder(Protocol):
    @property
    def identity(self) -> EmbeddingIdentity: ...

    @property
    def model_id(self) -> str:
        """The model name, shown in traces and stored on the version."""

    @property
    def dimensions(self) -> int: ...

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """One vector per text, in order. Raises EmbeddingError (the job is retried)."""

    async def embed_query(self, text: str) -> list[float]:
        """The vector for one search query."""


def validate_vectors(vectors: Any, *, count: int, dimensions: int) -> list[list[float]]:
    """Exactly ``count`` vectors of ``dimensions`` finite floats, or EmbeddingError."""
    out = [list(map(float, v)) for v in vectors]
    if len(out) != count:
        raise EmbeddingError(f"expected {count} vectors, got {len(out)}")
    for vector in out:
        if len(vector) != dimensions:
            raise EmbeddingError(f"expected {dimensions} dimensions, got {len(vector)}")
        if not all(math.isfinite(x) for x in vector):
            raise EmbeddingError("the provider returned a non-finite vector value")
        if not any(vector):
            raise EmbeddingError("the provider returned an all-zero vector")
    return out


def _check_texts(texts: Sequence[str]) -> None:
    if any(not isinstance(t, str) or not t.strip() for t in texts):
        raise EmbeddingError("cannot embed empty text")


class LocalBgeEmbedder:
    """``BAAI/bge-small-en-v1.5`` on CPU. The model is loaded once and shared; inference runs
    in a worker thread, one batch at a time, so memory stays bounded."""

    def __init__(self, settings: Settings, *, model: Any | None = None) -> None:
        self._identity = EmbeddingIdentity("local", BGE_SMALL.model, BGE_SMALL.revision, 384)
        self._batch_size = settings.embedding_batch_size
        self._limiter = anyio.CapacityLimiter(1)
        self._tokenizer: Any = None
        if model is not None:  # injected by tests
            self._model = model
            return
        try:
            directory = verify(BGE_SMALL, settings.embedding_cache_dir)
        except ModelFilesError as error:
            raise EmbeddingConfigurationError(str(error)) from error
        try:
            from fastembed import TextEmbedding

            started = time.perf_counter()
            self._model = TextEmbedding(
                BGE_SMALL.model,
                specific_model_path=str(directory),
                local_files_only=True,
                threads=settings.embedding_threads,
                cuda=False,
            )
            from tokenizers import Tokenizer

            self._tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
            self._tokenizer.no_truncation()
            self._tokenizer.no_padding()
        except Exception as error:
            raise EmbeddingConfigurationError(
                f"could not load {BGE_SMALL.model}: {type(error).__name__}"
            ) from error
        _log.info(
            "embedding_model_loaded",
            model=BGE_SMALL.model,
            revision=BGE_SMALL.revision,
            seconds=round(time.perf_counter() - started, 3),
        )

    @property
    def identity(self) -> EmbeddingIdentity:
        return self._identity

    @property
    def model_id(self) -> str:
        return self._identity.model

    @property
    def dimensions(self) -> int:
        return self._identity.dimensions

    def count_truncated(self, texts: Sequence[str]) -> int:
        """How many texts exceed the model's 512-token input (their tail is not embedded;
        BM25 still indexes all of it). Reported in ingestion metrics."""
        if self._tokenizer is None:
            return 0
        encoded = self._tokenizer.encode_batch(list(texts))
        return sum(1 for e in encoded if len(e.ids) > BGE_MAX_TOKENS)

    async def _run(self, texts: list[str]) -> list[list[float]]:
        def work() -> list[Any]:
            return list(self._model.embed(texts, batch_size=self._batch_size))

        try:
            raw = await anyio.to_thread.run_sync(work, limiter=self._limiter)
        except Exception as error:
            raise EmbeddingError(f"local inference failed: {type(error).__name__}") from error
        return validate_vectors(raw, count=len(texts), dimensions=self.dimensions)

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        _check_texts(texts)
        out: list[list[float]] = []
        for i in range(0, len(texts), self._batch_size):
            out.extend(await self._run(list(texts[i : i + self._batch_size])))
        return out

    async def embed_query(self, text: str) -> list[float]:
        _check_texts([text])
        [vector] = await self._run([BGE_QUERY_INSTRUCTION + text])
        return vector


class GeminiEmbedder:
    """``gemini-embedding-001`` through the Gemini API (``batchEmbedContents``), 768 dimensions.
    The key travels in a header; texts and keys are never logged."""

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
        *,
        sleep: Any = asyncio.sleep,
    ) -> None:
        assert settings.gemini_embedding_api_key is not None
        self._identity = EmbeddingIdentity("gemini", "gemini-embedding-001", "api", 768)
        self._key = settings.gemini_embedding_api_key.get_secret_value()
        base = str(
            settings.gemini_embedding_base_url or "https://generativelanguage.googleapis.com"
        )
        self._url = f"{base.rstrip('/')}/v1beta/models/gemini-embedding-001:batchEmbedContents"
        self._client = client or httpx.AsyncClient(
            timeout=settings.gemini_embedding_timeout_seconds
        )
        self._max_retries = settings.gemini_embedding_max_retries
        self._interval = 60.0 / settings.gemini_embedding_requests_per_minute
        self._next_slot = 0.0
        self._slot_lock = asyncio.Lock()
        self._sleep = sleep
        self.usage = {"requests": 0, "texts": 0, "retries": 0, "failures": 0}

    @property
    def identity(self) -> EmbeddingIdentity:
        return self._identity

    @property
    def model_id(self) -> str:
        return self._identity.model

    @property
    def dimensions(self) -> int:
        return self._identity.dimensions

    async def _throttle(self) -> None:
        async with self._slot_lock:
            now = time.monotonic()
            wait = self._next_slot - now
            self._next_slot = max(now, self._next_slot) + self._interval
        if wait > 0:
            await self._sleep(wait)

    async def _batch(self, texts: list[str], task: str) -> list[list[float]]:
        body = {
            "requests": [
                {
                    "model": "models/gemini-embedding-001",
                    "content": {"parts": [{"text": t}]},
                    "taskType": task,
                    "outputDimensionality": self.dimensions,
                }
                for t in texts
            ]
        }
        last = "unknown"
        for attempt in range(self._max_retries + 1):
            await self._throttle()
            started = time.perf_counter()
            try:
                response = await self._client.post(
                    self._url, json=body, headers={"x-goog-api-key": self._key}
                )
            except httpx.HTTPError as error:
                last = type(error).__name__
            else:
                self.usage["requests"] += 1
                if response.status_code == 200:
                    try:
                        values = [e["values"] for e in response.json()["embeddings"]]
                    except (KeyError, TypeError, ValueError) as error:
                        self.usage["failures"] += 1
                        raise EmbeddingError("unexpected Gemini response shape") from error
                    self.usage["texts"] += len(texts)
                    _log.info(
                        "embedding_request",
                        provider="gemini",
                        model=self.model_id,
                        texts=len(texts),
                        task=task,
                        ms=round((time.perf_counter() - started) * 1000, 1),
                    )
                    return validate_vectors(values, count=len(texts), dimensions=self.dimensions)
                last = f"HTTP {response.status_code}"
                if response.status_code not in {408, 429, 500, 502, 503, 504}:
                    self.usage["failures"] += 1
                    raise EmbeddingError(f"Gemini refused the request ({last})")
                retry_after = response.headers.get("retry-after", "")
                if retry_after.isdigit() and attempt < self._max_retries:
                    self.usage["retries"] += 1
                    await self._sleep(min(float(retry_after), 60.0))
                    continue
            if attempt < self._max_retries:
                self.usage["retries"] += 1
                # Bounded exponential backoff with jitter: 1, 2, 4, 8 s ... capped at 30 s.
                await self._sleep(min(30.0, 2.0**attempt) * (0.5 + random.random() / 2))  # noqa: S311
        self.usage["failures"] += 1
        _log.warning("embedding_request_failed", provider="gemini", reason=last)
        raise EmbeddingError(f"Gemini embedding failed after retries ({last})")

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        _check_texts(texts)
        out: list[list[float]] = []
        for i in range(0, len(texts), GEMINI_BATCH_LIMIT):
            out.extend(
                await self._batch(list(texts[i : i + GEMINI_BATCH_LIMIT]), "RETRIEVAL_DOCUMENT")
            )
        return out

    async def embed_query(self, text: str) -> list[float]:
        _check_texts([text])
        [vector] = await self._batch([text], "RETRIEVAL_QUERY")
        return vector


def build_embedder(settings: Settings) -> Embedder | None:
    """The configured provider, or None for keyword-only. Never substitutes another model."""
    if settings.embedding_provider == "none":
        return None
    expected = EMBEDDING_SPECS[settings.embedding_provider]
    assert (settings.embedding_model, settings.embedding_dimensions) == expected
    if settings.embedding_provider == "local":
        return LocalBgeEmbedder(settings)
    return GeminiEmbedder(settings)

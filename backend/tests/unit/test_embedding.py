"""Embedding adapters, identity and configuration (ADR-011).

The Gemini adapter is exercised only against a mocked transport here: these tests do NOT
verify the live Gemini API. The local adapter is tested with an injected stand-in model;
real BGE inference is in ``tests/integration/test_bge_real_model.py``.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.ingestion.embedding import (
    BGE_QUERY_INSTRUCTION,
    EmbeddingConfigurationError,
    EmbeddingError,
    EmbeddingIdentity,
    GeminiEmbedder,
    LocalBgeEmbedder,
    build_embedder,
    validate_vectors,
)
from app.ingestion.model_files import BGE_SMALL, ModelFilesError, verify
from tests.conftest import make_settings

KEY = "test-gemini-key-not-real-000000"


class StubModel:
    """Stands in for fastembed.TextEmbedding: records inputs, returns fixed vectors."""

    def __init__(self, dims: int = 384, value: float = 0.1) -> None:
        self.dims = dims
        self.value = value
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str], batch_size: int) -> Any:
        self.calls.append(list(texts))
        return iter([[self.value] * self.dims for _ in texts])


def local(model: StubModel, **overrides: Any) -> LocalBgeEmbedder:
    return LocalBgeEmbedder(make_settings(embedding_provider="none", **overrides), model=model)


# --- identity ------------------------------------------------------------------------------


def test_identities_name_separate_collections() -> None:
    bge = EmbeddingIdentity("local", "BAAI/bge-small-en-v1.5", BGE_SMALL.revision, 384)
    gemini = EmbeddingIdentity("gemini", "gemini-embedding-001", "api", 768)
    assert bge.collection_suffix == "bge_small_384"
    assert gemini.collection_suffix == "gemini_768"
    assert bge.key != gemini.key
    assert bge.key == f"local:BAAI/bge-small-en-v1.5@{BGE_SMALL.revision}:384:v1"


def test_a_new_document_format_gets_a_new_collection() -> None:
    v1 = EmbeddingIdentity("local", "BAAI/bge-small-en-v1.5", "r", 384)
    v2 = EmbeddingIdentity("local", "BAAI/bge-small-en-v1.5", "r", 384, format_version=2)
    assert v1.collection_suffix != v2.collection_suffix and v1.key != v2.key


def test_identity_metadata_carries_everything_needed_to_audit_a_vector() -> None:
    meta = EmbeddingIdentity("gemini", "gemini-embedding-001", "api", 768).as_metadata()
    assert set(meta) == {"provider", "model", "revision", "dimensions", "format_version", "key"}


# --- vector validation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("vectors", "count", "dims", "message"),
    [
        ([[0.1, 0.2]], 2, 2, "expected 2 vectors"),
        ([[0.1]], 1, 2, "expected 2 dimensions"),
        ([[0.1, float("nan")]], 1, 2, "non-finite"),
        ([[0.1, float("inf")]], 1, 2, "non-finite"),
        ([[0.0, 0.0]], 1, 2, "all-zero"),
    ],
)
def test_unusable_vectors_are_rejected(
    vectors: list[list[float]], count: int, dims: int, message: str
) -> None:
    with pytest.raises(EmbeddingError, match=message):
        validate_vectors(vectors, count=count, dimensions=dims)


def test_valid_vectors_pass() -> None:
    assert validate_vectors([[0.5, -0.5]], count=1, dimensions=2) == [[0.5, -0.5]]


# --- local BGE adapter (stub model) ---------------------------------------------------------


async def test_queries_get_the_bge_instruction_and_documents_do_not() -> None:
    model = StubModel()
    embedder = local(model)
    await embedder.embed_documents(["Employees accrue leave monthly."])
    await embedder.embed_query("how much leave do I get")
    assert model.calls[0] == ["Employees accrue leave monthly."]
    assert model.calls[1] == [BGE_QUERY_INSTRUCTION + "how much leave do I get"]


async def test_documents_are_embedded_in_bounded_batches() -> None:
    model = StubModel()
    embedder = local(model, embedding_batch_size=4)
    out = await embedder.embed_documents([f"text {i}" for i in range(10)])
    assert len(out) == 10 and [len(c) for c in model.calls] == [4, 4, 2]


async def test_empty_texts_are_refused() -> None:
    embedder = local(StubModel())
    with pytest.raises(EmbeddingError, match="empty"):
        await embedder.embed_documents(["fine", "   "])
    with pytest.raises(EmbeddingError, match="empty"):
        await embedder.embed_query("")


async def test_an_empty_batch_is_a_no_op() -> None:
    model = StubModel()
    assert await local(model).embed_documents([]) == []
    assert model.calls == []


async def test_wrong_dimensions_from_the_model_are_an_error() -> None:
    with pytest.raises(EmbeddingError, match="384 dimensions"):
        await local(StubModel(dims=128)).embed_documents(["x"])


async def test_model_crashes_become_embedding_errors_without_text() -> None:
    class Broken(StubModel):
        def embed(self, texts: list[str], batch_size: int) -> Any:
            raise RuntimeError(f"bad input {texts}")

    with pytest.raises(EmbeddingError) as caught:
        await local(Broken()).embed_documents(["confidential salary table"])
    assert "confidential" not in str(caught.value)


def test_local_provider_refuses_to_start_without_verified_files(tmp_path: Any) -> None:
    settings = make_settings(embedding_provider="local", embedding_cache_dir=str(tmp_path))
    with pytest.raises(EmbeddingConfigurationError, match="model_files prepare"):
        build_embedder(settings)


def test_a_tampered_model_file_is_refused(tmp_path: Any) -> None:
    directory = BGE_SMALL.path(str(tmp_path))
    directory.mkdir(parents=True)
    for name in BGE_SMALL.files:
        (directory / name).write_bytes(b"not the pinned file")
    with pytest.raises(ModelFilesError, match="has SHA-256"):
        verify(BGE_SMALL, str(tmp_path))


def test_the_model_is_pinned_to_an_immutable_revision() -> None:
    assert len(BGE_SMALL.revision) == 40 and all(
        c in "0123456789abcdef" for c in BGE_SMALL.revision
    )
    assert all(len(sha) == 64 for sha in BGE_SMALL.files.values())
    assert "model_optimized.onnx" in BGE_SMALL.files and BGE_SMALL.license == "MIT"


# --- configuration --------------------------------------------------------------------------


def test_local_is_the_default_provider_and_needs_no_key() -> None:
    from app.core.settings import Settings

    fields = Settings.model_fields
    assert fields["embedding_provider"].default == "local"
    assert fields["embedding_model"].default == "BAAI/bge-small-en-v1.5"
    assert fields["embedding_dimensions"].default == 384
    assert fields["gemini_embedding_api_key"].default is None
    # A missing Gemini key does not block a local configuration.
    settings = make_settings(embedding_provider="local")
    assert settings.gemini_embedding_api_key is None


def test_none_disables_embeddings() -> None:
    assert build_embedder(make_settings(embedding_provider="none")) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"embedding_provider": "local", "embedding_model": "BAAI/bge-base-en-v1.5"},
        {"embedding_provider": "local", "embedding_dimensions": 768},
        {
            "embedding_provider": "gemini",
            "gemini_embedding_api_key": KEY,
            "gemini_embedding_paid_tier": True,
        },  # model/dims still the BGE defaults: never silently switched
    ],
)
def test_unapproved_model_or_dimension_combinations_are_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="supports only"):
        make_settings(**overrides)


def test_gemini_requires_a_key() -> None:
    with pytest.raises(ValidationError, match="requires gemini_embedding_api_key"):
        make_settings(**_gemini(gemini_embedding_api_key=None))


def test_gemini_requires_an_explicit_paid_tier_declaration() -> None:
    with pytest.raises(ValidationError, match="PAID_TIER"):
        make_settings(**_gemini(gemini_embedding_paid_tier=False))


def test_the_gemini_key_is_a_secret_value() -> None:
    settings = make_settings(**_gemini())
    assert KEY in settings.secret_values()
    assert KEY not in repr(settings)


def _gemini(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "embedding_provider": "gemini",
        "embedding_model": "gemini-embedding-001",
        "embedding_dimensions": 768,
        "gemini_embedding_api_key": KEY,
        "gemini_embedding_paid_tier": True,
        "gemini_embedding_base_url": "https://gemini.test",
        "gemini_embedding_max_retries": 3,
    }
    values.update(overrides)
    return values


# --- Gemini adapter (MOCKED transport only) ----------------------------------------------------


class Recorder:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, httpx.Response)
        return item


def ok(count: int, dims: int = 768) -> httpx.Response:
    return httpx.Response(200, json={"embeddings": [{"values": [0.01] * dims}] * count})


def gemini(recorder: Recorder, sleeps: list[float] | None = None) -> GeminiEmbedder:
    async def sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)

    client = httpx.AsyncClient(transport=httpx.MockTransport(recorder))
    return GeminiEmbedder(make_settings(**_gemini()), client, sleep=sleep)


async def test_gemini_uses_task_types_dimensions_and_a_header_key() -> None:
    recorder = Recorder([ok(2), ok(1)])
    embedder = gemini(recorder)
    await embedder.embed_documents(["a", "b"])
    await embedder.embed_query("q")
    first, second = (json.loads(r.content) for r in recorder.requests)
    assert {r["taskType"] for r in first["requests"]} == {"RETRIEVAL_DOCUMENT"}
    assert second["requests"][0]["taskType"] == "RETRIEVAL_QUERY"
    assert all(r["outputDimensionality"] == 768 for r in first["requests"])
    request = recorder.requests[0]
    assert request.url.path.endswith("/models/gemini-embedding-001:batchEmbedContents")
    assert request.headers["x-goog-api-key"] == KEY
    assert KEY not in str(request.url)  # never in the URL (and so never in access logs)


async def test_gemini_batches_at_the_api_limit() -> None:
    recorder = Recorder([ok(100), ok(100), ok(50)])
    out = await gemini(recorder).embed_documents([f"t{i}" for i in range(250)])
    sizes = [len(json.loads(r.content)["requests"]) for r in recorder.requests]
    assert len(out) == 250 and sizes == [100, 100, 50]


async def test_gemini_retries_transient_failures_with_bounded_backoff() -> None:
    sleeps: list[float] = []
    recorder = Recorder([httpx.Response(503), httpx.ConnectTimeout("t"), ok(1)])
    embedder = gemini(recorder, sleeps)
    assert len(await embedder.embed_documents(["x"])) == 1
    assert embedder.usage["retries"] == 2 and len(recorder.requests) == 3
    assert sleeps and max(sleeps) <= 30  # backoff and rate-limit waits are bounded


async def test_gemini_honours_retry_after_but_caps_it() -> None:
    sleeps: list[float] = []
    recorder = Recorder([httpx.Response(429, headers={"retry-after": "7"}), ok(1)])
    await gemini(recorder, sleeps).embed_query("x")
    assert 7.0 in sleeps
    sleeps.clear()
    recorder = Recorder([httpx.Response(429, headers={"retry-after": "3600"}), ok(1)])
    await gemini(recorder, sleeps).embed_query("x")
    assert max(sleeps) == 60.0


async def test_gemini_gives_up_after_the_retry_budget() -> None:
    recorder = Recorder([httpx.Response(500)] * 4)
    embedder = gemini(recorder)
    with pytest.raises(EmbeddingError, match="after retries"):
        await embedder.embed_documents(["x"])
    assert len(recorder.requests) == 4 and embedder.usage["failures"] == 1


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_gemini_does_not_retry_permanent_errors(status: int) -> None:
    recorder = Recorder([httpx.Response(status, json={"error": {"message": "echo: secret"}})])
    with pytest.raises(EmbeddingError) as caught:
        await gemini(recorder).embed_documents(["x"])
    assert len(recorder.requests) == 1
    assert "secret" not in str(caught.value)  # the provider's message is not propagated


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"unexpected": True}),
        ok(1, dims=3072),
        httpx.Response(200, content=b'{"embeddings": [{"values": [' + b"NaN," * 767 + b"NaN]}]}"),
        ok(2),  # wrong count
    ],
)
async def test_gemini_rejects_malformed_responses(response: httpx.Response) -> None:
    with pytest.raises(EmbeddingError):
        await gemini(Recorder([response])).embed_query("x")


async def test_gemini_never_logs_text_or_key(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    recorder = Recorder(
        [httpx.Response(503), ok(1), httpx.Response(500)] + [httpx.Response(500)] * 3
    )
    embedder = gemini(recorder)
    await embedder.embed_documents(["the merger closes on friday"])
    with pytest.raises(EmbeddingError):
        await embedder.embed_query("salary of the cfo")
    logged = caplog.text
    assert "merger" not in logged and "salary" not in logged and KEY not in logged

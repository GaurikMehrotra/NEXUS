"""Contract tests for the network answer generators, with a MOCKED transport.

No request leaves the process: httpx.MockTransport stands in for the provider. These tests
check the request each adapter builds and how it reads responses and failures. They are not
live-provider verification; a real provider can still differ from the documented contract.
"""

import json
from typing import Any

import httpx
import pytest

from app.answering.generator import (
    GeminiGenerator,
    GeneratorError,
    OpenAICompatibleGenerator,
    build_generator,
)
from tests.conftest import make_settings

FAKE_KEY = "test-key-not-real"


def client_returning(
    seen: list[httpx.Request], status: int = 200, payload: Any = None, raw: bytes | None = None
) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if raw is not None:
            return httpx.Response(status, content=raw)
        return httpx.Response(status, json=payload)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def gemini_settings() -> Any:
    return make_settings(
        generator_provider="gemini", generator_model="test-model", generator_api_key=FAKE_KEY
    )


def openai_settings(**extra: Any) -> Any:
    return make_settings(
        generator_provider="openai_compatible",
        generator_model="test-model",
        generator_base_url="http://llm.invalid/v1",
        **extra,
    )


async def test_gemini_request_and_response_contract() -> None:
    seen: list[httpx.Request] = []
    payload = {
        "candidates": [{"content": {"parts": [{"text": '{"a":'}, {"text": "1}"}]}}],
        "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 7},
    }
    gen = GeminiGenerator(gemini_settings(), client_returning(seen, payload=payload))
    out = await gen.generate("SYS", "USER", max_tokens=99)
    assert (out.text, out.input_tokens, out.output_tokens) == ('{"a":1}', 11, 7)
    request = seen[0]
    assert str(request.url) == (
        "https://generativelanguage.googleapis.com/v1beta/models/test-model:generateContent"
    )
    # The key travels in a header and never in the URL, which ends up in logs.
    assert request.headers["x-goog-api-key"] == FAKE_KEY and FAKE_KEY not in str(request.url)
    body = json.loads(request.content)
    assert body["systemInstruction"]["parts"][0]["text"] == "SYS"
    assert body["contents"] == [{"role": "user", "parts": [{"text": "USER"}]}]
    assert body["generationConfig"]["maxOutputTokens"] == 99
    assert body["generationConfig"]["temperature"] == 0


async def test_openai_compatible_request_and_response_contract() -> None:
    seen: list[httpx.Request] = []
    payload = {
        "choices": [{"message": {"content": "hello"}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2},
    }
    gen = OpenAICompatibleGenerator(
        openai_settings(generator_api_key=FAKE_KEY), client_returning(seen, payload=payload)
    )
    out = await gen.generate("SYS", "USER", max_tokens=50)
    assert (out.text, out.input_tokens, out.output_tokens) == ("hello", 5, 2)
    request = seen[0]
    assert str(request.url) == "http://llm.invalid/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {FAKE_KEY}"
    body = json.loads(request.content)
    assert body["model"] == "test-model" and body["max_tokens"] == 50
    assert body["messages"] == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "USER"},
    ]


async def test_openai_compatible_without_key_sends_no_authorization() -> None:
    seen: list[httpx.Request] = []
    payload = {"choices": [{"message": {"content": None}}]}
    gen = OpenAICompatibleGenerator(openai_settings(), client_returning(seen, payload=payload))
    out = await gen.generate("s", "u", max_tokens=64)
    assert (out.text, out.input_tokens, out.output_tokens) == ("", 0, 0)
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize(
    ("status", "payload", "raw"),
    [
        (500, {"error": "boom"}, None),
        (429, {"error": "rate limited"}, None),
        (200, {"candidates": []}, None),  # e.g. a blocked prompt returns no candidates
        (200, {"candidates": [{"finishReason": "SAFETY"}]}, None),
        (200, None, b"not json"),
    ],
)
async def test_gemini_failures_become_generator_errors_without_the_key(
    status: int, payload: Any, raw: bytes | None
) -> None:
    gen = GeminiGenerator(gemini_settings(), client_returning([], status, payload, raw))
    with pytest.raises(GeneratorError) as caught:
        await gen.generate("s", "u", max_tokens=64)
    assert FAKE_KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("status", "payload"),
    [(503, {"error": "down"}), (200, {"choices": []}), (200, {"unexpected": True})],
)
async def test_openai_compatible_failures_become_generator_errors(
    status: int, payload: Any
) -> None:
    gen = OpenAICompatibleGenerator(
        openai_settings(generator_api_key=FAKE_KEY), client_returning([], status, payload)
    )
    with pytest.raises(GeneratorError) as caught:
        await gen.generate("s", "u", max_tokens=64)
    assert FAKE_KEY not in str(caught.value)


async def test_transport_errors_become_generator_errors() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    with pytest.raises(GeneratorError):
        await OpenAICompatibleGenerator(openai_settings(), client).generate("s", "u", max_tokens=64)


def test_build_generator_selects_the_configured_adapter() -> None:
    assert build_generator(make_settings()) is None
    assert isinstance(build_generator(gemini_settings()), GeminiGenerator)
    assert isinstance(build_generator(openai_settings()), OpenAICompatibleGenerator)

"""Answer generators (ADR-010). Network adapters are thin; tests use a fake."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.settings import Settings


class GeneratorError(Exception):
    """The provider failed or returned an unusable response."""


@dataclass(frozen=True)
class Generation:
    text: str
    input_tokens: int
    output_tokens: int


class Generator(Protocol):
    provider: str
    model_id: str

    async def generate(self, system: str, user: str, *, max_tokens: int) -> Generation: ...


class GeminiGenerator:
    provider = "gemini"

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        assert settings.generator_model
        assert settings.generator_api_key
        self.model_id = settings.generator_model
        self._key = settings.generator_api_key.get_secret_value()
        base = str(settings.generator_base_url or "https://generativelanguage.googleapis.com")
        self._base = base.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=settings.generator_timeout_seconds)

    async def generate(self, system: str, user: str, *, max_tokens: int) -> Generation:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": max_tokens,
                "responseMimeType": "application/json",
            },
        }
        try:
            # The key travels in a header, never in the URL (URLs end up in logs).
            r = await self._client.post(
                f"{self._base}/v1beta/models/{self.model_id}:generateContent",
                json=body,
                headers={"x-goog-api-key": self._key},
            )
            r.raise_for_status()
            data = r.json()
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
            usage = data.get("usageMetadata", {})
            return Generation(
                text,
                int(usage.get("promptTokenCount", 0)),
                int(usage.get("candidatesTokenCount", 0)),
            )
        except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
            raise GeneratorError(type(exc).__name__) from exc


class OpenAICompatibleGenerator:
    """Any server speaking the chat-completions protocol (llama.cpp, vLLM, Ollama, ...)."""

    provider = "openai_compatible"

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        assert settings.generator_model
        assert settings.generator_base_url
        self.model_id = settings.generator_model
        self._base = str(settings.generator_base_url).rstrip("/")
        self._key = (
            settings.generator_api_key.get_secret_value() if settings.generator_api_key else None
        )
        self._client = client or httpx.AsyncClient(timeout=settings.generator_timeout_seconds)

    async def generate(self, system: str, user: str, *, max_tokens: int) -> Generation:
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        body = {
            "model": self.model_id,
            "temperature": 0,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        try:
            r = await self._client.post(
                f"{self._base}/chat/completions", json=body, headers=headers
            )
            r.raise_for_status()
            data = r.json()
            usage = data.get("usage", {})
            return Generation(
                data["choices"][0]["message"]["content"] or "",
                int(usage.get("prompt_tokens", 0)),
                int(usage.get("completion_tokens", 0)),
            )
        except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
            raise GeneratorError(type(exc).__name__) from exc


def build_generator(settings: Settings) -> Generator | None:
    if settings.generator_provider == "gemini":
        return GeminiGenerator(settings)
    if settings.generator_provider == "openai_compatible":
        return OpenAICompatibleGenerator(settings)
    return None

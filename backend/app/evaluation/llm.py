"""Local LLM client (Ollama) with schema-constrained JSON output.

Ollama compiles the JSON schema into a grammar, so the model can only emit structurally valid
output (e.g. a level must be one of 0-4). Calls retry on transport errors, are bounded by timeouts,
and report token usage for capacity planning.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import get_settings

log = logging.getLogger("citadel.llm")


class LLMError(Exception):
    def __init__(self, message: str, *, retriable: bool = True):
        super().__init__(message)
        self.retriable = retriable


@dataclass
class ModelInfo:
    name: str
    digest: str
    family: str | None = None
    parameter_size: str | None = None
    quantization: str | None = None
    context_length: int | None = None


@dataclass
class Usage:
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0
    cache_hits: int = 0

    def add(self, other: Usage) -> None:
        self.calls += other.calls
        self.tokens_in += other.tokens_in
        self.tokens_out += other.tokens_out
        self.seconds += other.seconds
        self.cache_hits += other.cache_hits


class LLMBackend(Protocol):
    usage: Usage

    async def info(self) -> ModelInfo: ...

    async def chat_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        seed: int,
        temperature: float,
        num_predict: int,
    ) -> dict[str, Any]: ...


@dataclass
class OllamaClient:
    base_url: str
    model: str
    num_ctx: int
    timeout: float
    keep_alive: str = "30m"
    think: bool | None = None
    usage: Usage = field(default_factory=Usage)
    _client: httpx.AsyncClient | None = None
    _info: ModelInfo | None = None

    @classmethod
    def from_settings(cls) -> OllamaClient:
        s = get_settings()
        return cls(
            base_url=s.ollama_url.rstrip("/"),
            model=s.llm_model,
            num_ctx=s.llm_num_ctx,
            timeout=float(s.llm_timeout_seconds),
            keep_alive=s.llm_keep_alive,
            think=s.llm_think,
        )

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self.base_url, timeout=httpx.Timeout(self.timeout, connect=10.0))
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def info(self) -> ModelInfo:
        if self._info is not None:
            return self._info
        try:
            tags = (await self._http().get("/api/tags")).json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(f"Ollama is not reachable at {self.base_url}: {exc}") from exc
        wanted = {self.model, self.model if ":" in self.model else f"{self.model}:latest"}
        model = next((m for m in tags.get("models", []) if m.get("name") in wanted or m.get("model") in wanted), None)
        if model is None:
            raise LLMError(
                f"Model {self.model!r} is not installed in Ollama. Run scripts/setup-llm to install it.",
                retriable=True,
            )
        details = model.get("details") or {}
        context_length = None
        try:
            show = (await self._http().post("/api/show", json={"model": self.model})).json()
            for key, value in (show.get("model_info") or {}).items():
                if key.endswith(".context_length"):
                    context_length = int(value)
        except (httpx.HTTPError, ValueError, TypeError):
            pass
        self._info = ModelInfo(
            name=self.model,
            digest=str(model.get("digest", ""))[:64],
            family=details.get("family"),
            parameter_size=details.get("parameter_size"),
            quantization=details.get("quantization_level"),
            context_length=context_length,
        )
        return self._info

    async def chat_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        seed: int,
        temperature: float,
        num_predict: int,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "format": schema,
            "keep_alive": self.keep_alive,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {
                "temperature": temperature,
                "seed": seed,
                "num_ctx": self.num_ctx,
                "num_predict": num_predict,
                "top_p": 0.9,
                "repeat_penalty": 1.05,
            },
        }
        if self.think is not None:
            body["think"] = self.think
        last_error: Exception | None = None
        for attempt in range(3):
            started = time.monotonic()
            try:
                response = await self._http().post("/api/chat", json=body)
                if response.status_code >= 500:
                    raise LLMError(f"Ollama error {response.status_code}: {response.text[:200]}")
                if response.status_code >= 400:
                    raise LLMError(f"Ollama rejected the request: {response.text[:300]}", retriable=False)
                data = response.json()
                content = (data.get("message") or {}).get("content", "")
                self.usage.calls += 1
                self.usage.tokens_in += int(data.get("prompt_eval_count") or 0)
                self.usage.tokens_out += int(data.get("eval_count") or 0)
                self.usage.seconds += time.monotonic() - started
                parsed = json.loads(content)
                if not isinstance(parsed, dict):
                    raise ValueError("top-level JSON is not an object")
                return parsed
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = LLMError(f"Ollama transport error: {exc}")
            except ValueError as exc:  # truncated or malformed JSON: retry with a new seed
                last_error = LLMError(f"Model returned invalid JSON: {exc}")
                body["options"]["seed"] = seed + 1000 * (attempt + 1)
            except LLMError as exc:
                if not exc.retriable:
                    raise
                last_error = exc
            await asyncio.sleep(1.5 * (attempt + 1))
        assert last_error is not None
        raise last_error if isinstance(last_error, LLMError) else LLMError(str(last_error))


def estimate_tokens(text: str) -> int:
    """Conservative token estimate for code (about 3.2 characters per token)."""
    return int(len(text) / 3.2) + 1

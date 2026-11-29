"""Real-model provider discovery and a bounded, recording Ollama client.

This module is deliberately small: it discovers what is actually configured on
the local provider (never assuming a model name from documentation) and offers a
chat client whose sampling parameters and per-call outcomes are recorded for the
evaluation report. It never prints or stores credentials.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import httpx

from app.core.config import settings


class ProviderError(Exception):
    """The provider is unreachable or returned an unusable response."""


def _is_local(base_url: str) -> bool:
    return any(host in base_url for host in ("127.0.0.1", "localhost", "0.0.0.0", "::1"))


async def discover(base_url: str | None = None, timeout: float = 15.0) -> dict:
    """Return a provider inventory. Never raises; reports unavailability."""
    base = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
    inventory: dict = {
        "provider": "ollama",
        "base_url": base,
        "local": _is_local(base),
        "chat_model": settings.CHAT_MODEL,
        "embedding_model": settings.EMBEDDING_MODEL,
        "available": False,
        "version": None,
        "models": [],
        "error": None,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            version = (await client.get(f"{base}/api/version")).json()
            tags = (await client.get(f"{base}/api/tags")).json()
        inventory["version"] = version.get("version")
        for item in tags.get("models", []):
            details = item.get("details", {}) or {}
            inventory["models"].append(
                {
                    "name": item.get("name"),
                    "digest": item.get("digest"),
                    "family": details.get("family"),
                    "families": details.get("families"),
                    "parameter_size": details.get("parameter_size"),
                    "quantization": details.get("quantization_level"),
                    "context_length": details.get("context_length"),
                    "embedding_length": details.get("embedding_length"),
                    "capabilities": item.get("capabilities", []),
                }
            )
        inventory["available"] = True
    except Exception as exc:  # noqa: BLE001 - reported, never hidden
        inventory["error"] = f"{type(exc).__name__}: {exc}"
    return inventory


@dataclass
class CallRecord:
    ok: bool
    latency_ms: int
    prompt_chars: int
    response_chars: int = 0
    eval_count: int | None = None
    error: str | None = None

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "latency_ms": self.latency_ms,
            "prompt_chars": self.prompt_chars,
            "response_chars": self.response_chars,
            "eval_count": self.eval_count,
            "error": self.error,
        }


@dataclass
class BoundedChatClient:
    """Real Ollama chat client with explicit sampling parameters.

    ``think=False`` disables the reasoning phase of reasoning models so a call is
    bounded and reproducible. ``num_predict`` caps output length.
    """

    base_url: str | None = None
    model: str | None = None
    temperature: float = 0.0
    top_p: float | None = None
    num_predict: int = 256
    think: bool = False
    timeout: float = 120.0
    calls: list[CallRecord] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.base_url = (self.base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = self.model or settings.CHAT_MODEL

    def _options(self) -> dict:
        options: dict = {"temperature": self.temperature, "num_predict": self.num_predict}
        if self.top_p is not None:
            options["top_p"] = self.top_p
        return options

    async def generate(self, *, system: str, prompt: str) -> str:
        payload = {
            "model": self.model,
            "stream": False,
            "think": self.think,
            "options": self._options(),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        }
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(f"{self.base_url}/api/chat", json=payload)
                response.raise_for_status()
                body = response.json()
        except Exception as exc:  # noqa: BLE001 - recorded as a provider failure
            self.calls.append(
                CallRecord(
                    ok=False,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    prompt_chars=len(prompt),
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
            raise ProviderError(f"chat request failed: {exc}") from exc

        content = (body.get("message") or {}).get("content")
        if not isinstance(content, str) or not content.strip():
            self.calls.append(
                CallRecord(
                    ok=False,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    prompt_chars=len(prompt),
                    eval_count=body.get("eval_count"),
                    error="empty content",
                )
            )
            raise ProviderError("chat response contained no content")
        self.calls.append(
            CallRecord(
                ok=True,
                latency_ms=int((time.perf_counter() - started) * 1000),
                prompt_chars=len(prompt),
                response_chars=len(content),
                eval_count=body.get("eval_count"),
            )
        )
        return content


@dataclass
class RecordingChat:
    """Wrap any ChatClient, counting calls and timing them (pipeline mode)."""

    inner: object
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def model(self) -> str:
        return getattr(self.inner, "model", "unknown")

    async def generate(self, *, system: str, prompt: str) -> str:
        started = time.perf_counter()
        try:
            content = await self.inner.generate(system=system, prompt=prompt)
        except Exception as exc:  # noqa: BLE001 - recorded then re-raised
            self.calls.append(
                CallRecord(
                    ok=False,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    prompt_chars=len(prompt),
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
            raise
        self.calls.append(
            CallRecord(
                ok=True,
                latency_ms=int((time.perf_counter() - started) * 1000),
                prompt_chars=len(prompt),
                response_chars=len(content),
            )
        )
        return content

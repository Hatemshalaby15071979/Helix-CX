"""Async circuit breaker for external providers (Phase 3F-C).

States: CLOSED -> OPEN -> HALF_OPEN -> CLOSED/OPEN. Thread/async safe via
asyncio.Lock. Only external services (Ollama/embeddings/LLM/HTTP) are wrapped;
local database work is deliberately not circuit-broken.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.core.config import settings
from app.observability.metrics import (
    record_circuit_rejection,
    record_provider_error,
    set_circuit_state,
)

_log = logging.getLogger(__name__)
T = TypeVar("T")

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class CircuitOpenError(Exception):
    """Raised when a call is rejected by an open circuit."""


class CircuitBreaker:
    def __init__(self, provider: str):
        self.provider = provider
        self._state = CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._half_open_calls = 0
        self._lock = asyncio.Lock()

    @property
    def state(self) -> str:
        return self._state

    def _transition(self, to: str) -> None:
        if self._state == to:
            return
        self._state = to
        set_circuit_state(self.provider, to)
        _log.warning("Circuit breaker for %s transitioned to %s", self.provider, to)

    async def _before_call(self) -> None:
        async with self._lock:
            if self._state == OPEN:
                if time.monotonic() - self._opened_at >= settings.CIRCUIT_BREAKER_RECOVERY_TIMEOUT:
                    self._state = HALF_OPEN
                    self._half_open_calls = 0
                    set_circuit_state(self.provider, HALF_OPEN)
                    _log.info("Circuit breaker for %s entering half-open", self.provider)
                else:
                    record_circuit_rejection(self.provider)
                    raise CircuitOpenError(f"{self.provider} circuit is open")
            if self._state == HALF_OPEN:
                if self._half_open_calls >= settings.CIRCUIT_BREAKER_HALF_OPEN_MAX_CALLS:
                    record_circuit_rejection(self.provider)
                    raise CircuitOpenError(
                        f"{self.provider} circuit is half-open; probe in progress"
                    )
                self._half_open_calls += 1

    async def _on_success(self) -> None:
        async with self._lock:
            self._failures = 0
            self._transition(CLOSED)

    async def _on_failure(self) -> None:
        async with self._lock:
            if self._state == HALF_OPEN:
                self._opened_at = time.monotonic()
                self._transition(OPEN)
                return
            self._failures += 1
            if self._failures >= settings.CIRCUIT_BREAKER_FAILURE_THRESHOLD:
                self._opened_at = time.monotonic()
                self._transition(OPEN)

    async def call(self, fn: Callable[[], Awaitable[T]]) -> T:
        """Execute an external call; raise typed errors, never return empty success."""
        if not settings.CIRCUIT_BREAKER_ENABLED:
            return await fn()
        await self._before_call()
        try:
            result = await fn()
        except Exception:
            record_provider_error(self.provider, "call")
            await self._on_failure()
            raise
        await self._on_success()
        return result


_BREAKERS: dict[str, CircuitBreaker] = {}


def get_breaker(provider: str) -> CircuitBreaker:
    if provider not in _BREAKERS:
        _BREAKERS[provider] = CircuitBreaker(provider)
    return _BREAKERS[provider]

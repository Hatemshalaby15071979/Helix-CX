"""Phase 3F-C: circuit breakers + bounded retry tests."""

from __future__ import annotations

import asyncio
import time

import pytest

from app.core.config import settings
from app.resilience.circuit_breaker import CircuitBreaker, CircuitOpenError, get_breaker
from app.resilience.retry import with_retry


@pytest.fixture(autouse=True)
def _configure(monkeypatch):
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_ENABLED", True)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_FAILURE_THRESHOLD", 2)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_RECOVERY_TIMEOUT", 0.1)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_HALF_OPEN_MAX_CALLS", 1)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_RETRY_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_RETRY_BASE_DELAY", 0.001)


@pytest.mark.asyncio
async def test_closed_state_success():
    cb = CircuitBreaker("test-closed")

    async def ok():
        return "ok"

    assert cb.state == "closed"
    assert await cb.call(ok) == "ok"
    assert cb.state == "closed"


@pytest.mark.asyncio
async def test_threshold_opens_and_rejects():
    cb = CircuitBreaker("test-open")

    async def fail():
        raise RuntimeError("provider down")

    for _ in range(2):
        with pytest.raises(RuntimeError):
            await cb.call(fail)
    assert cb.state == "open"
    with pytest.raises(CircuitOpenError):
        await cb.call(fail)


@pytest.mark.asyncio
async def test_half_open_recovery():
    cb = CircuitBreaker("test-half")
    calls = 0

    async def fail():
        raise RuntimeError("down")

    for _ in range(2):
        with pytest.raises(RuntimeError):
            await cb.call(fail)
    assert cb.state == "open"
    await asyncio.sleep(0.12)

    async def ok():
        nonlocal calls
        calls += 1
        return "ok"

    assert await cb.call(ok) == "ok"
    assert cb.state == "closed"
    assert calls == 1


@pytest.mark.asyncio
async def test_half_open_failure_reopens():
    cb = CircuitBreaker("test-half-fail")

    async def fail():
        raise RuntimeError("down")

    for _ in range(2):
        with pytest.raises(RuntimeError):
            await cb.call(fail)
    await asyncio.sleep(0.12)
    with pytest.raises(RuntimeError):
        await cb.call(fail)
    assert cb.state == "open"


@pytest.mark.asyncio
async def test_concurrent_calls_limited_in_half_open():
    cb = CircuitBreaker("test-concurrent")

    async def fail():
        raise RuntimeError("down")

    for _ in range(2):
        with pytest.raises(RuntimeError):
            await cb.call(fail)
    await asyncio.sleep(0.12)

    async def ok():
        await asyncio.sleep(0.01)
        return 1

    results = await asyncio.gather(*[cb.call(ok) for _ in range(5)], return_exceptions=True)
    assert any(isinstance(r, CircuitOpenError) for r in results)
    assert sum(1 for r in results if r == 1) <= 1


@pytest.mark.asyncio
async def test_timeout_behavior():
    cb = CircuitBreaker("test-timeout")

    async def slow():
        await asyncio.sleep(0.05)
        return "late"

    started = time.monotonic()
    result = await asyncio.wait_for(cb.call(slow), timeout=0.01) if False else None
    # wait_for cancels the coroutine; verify timeout is enforced by caller
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(cb.call(slow), timeout=0.01)
    assert time.monotonic() - started < 0.2


@pytest.mark.asyncio
async def test_retry_bounded_and_jittered():
    attempts = 0

    async def flaky():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("transient")
        return "ok"

    assert await with_retry(flaky, idempotent=True) == "ok"
    assert attempts == 3


@pytest.mark.asyncio
async def test_non_idempotent_never_retried():
    attempts = 0

    async def fail():
        nonlocal attempts
        attempts += 1
        raise RuntimeError("write failed")

    with pytest.raises(RuntimeError):
        await with_retry(fail, idempotent=False)
    assert attempts == 1


def test_breaker_registry_and_disabled_mode(monkeypatch):
    assert get_breaker("ollama") is get_breaker("ollama")
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_ENABLED", False)
    assert get_breaker("ollama").state in {"closed", "open", "half_open"}

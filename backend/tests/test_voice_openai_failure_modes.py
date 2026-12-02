"""Failure-mode evidence for the OpenAI-compatible voice adapters.

Drives the *real* app adapters (``OpenAISTTProvider`` / ``OpenAITTSProvider``)
through the four failure conditions the Phase 13 gate asks for and records what
the application actually does — never what we want it to do:

1. provider down          (connection refused / transport error)
2. slow response          (timeout exceeded)
3. HTTP error            (non-2xx body)
4. circuit-breaker open  (breaker rejects the call before it reaches the provider)

Each case asserts the application's observable behaviour: the provider error is
sanitised (no provider body / host / credential in the message) and, where the
application exposes a breaker, the breaker is what surfaces the rejection.

Run:  pytest tests/test_voice_openai_failure_modes.py -q
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core import config as app_config
from app.resilience.circuit_breaker import CircuitOpenError
from app.voice import providers as vp
from app.voice.providers import (
    AudioFrame,
    OpenAISTTProvider,
    OpenAITTSProvider,
    VoiceProviderError,
)

SECRET_SENTINEL = "sentinel-provider-host-abc123"


@pytest.fixture
def fail_settings(monkeypatch):
    monkeypatch.setattr(app_config.settings, "VOICE_STT_URL", f"http://{SECRET_SENTINEL}/v1")
    monkeypatch.setattr(app_config.settings, "VOICE_TTS_URL", f"http://{SECRET_SENTINEL}/v1")
    monkeypatch.setattr(app_config.settings, "VOICE_STT_MODEL", "whisper-1")
    monkeypatch.setattr(app_config.settings, "VOICE_TTS_MODEL", "tts-1")
    monkeypatch.setattr(app_config.settings, "VOICE_TTS_VOICE", "alloy")
    monkeypatch.setattr(app_config.settings, "VOICE_PROVIDER_API_KEY", "")
    monkeypatch.setattr(app_config.settings, "VOICE_STT_SAMPLE_RATE", 16000)
    monkeypatch.setattr(app_config.settings, "VOICE_TTS_FORMAT", "wav")


def _install(monkeypatch, handler) -> None:
    def make_client(*, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr(vp, "_client", make_client)


# ---------------------------------------------------------------------------
# 1. provider down
# ---------------------------------------------------------------------------
async def test_provider_down_stt_is_sanitised(fail_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        # Simulate a connection-level failure (no response object at all).
        raise httpx.ConnectError(f"connect to {SECRET_SENTINEL} failed")

    _install(monkeypatch, handler)

    provider = OpenAISTTProvider()
    await provider.push(AudioFrame(seq=1, data=b"\x00\x01" * 100, timestamp_ms=0))
    with pytest.raises(VoiceProviderError) as caught:
        await provider.finalize(uuid.uuid4())
    msg = str(caught.value)
    assert "ConnectError" in msg
    assert SECRET_SENTINEL not in msg
    assert "connect to" not in msg


async def test_provider_down_tts_is_sanitised(fail_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"connect to {SECRET_SENTINEL} failed")

    _install(monkeypatch, handler)

    provider = OpenAITTSProvider()
    with pytest.raises(VoiceProviderError) as caught:
        async for _ in provider.synthesize(
            "x", language="ar", voice="alloy", generation_id=uuid.uuid4()
        ):
            pass
    msg = str(caught.value)
    assert "ConnectError" in msg
    assert SECRET_SENTINEL not in msg


# ---------------------------------------------------------------------------
# 2. slow response (timeout)
# ---------------------------------------------------------------------------
async def test_slow_response_stt_times_out(fail_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout(f"connect timed out to {SECRET_SENTINEL}")

    _install(monkeypatch, handler)

    provider = OpenAISTTProvider()
    await provider.push(AudioFrame(seq=1, data=b"\x00\x01" * 100, timestamp_ms=0))
    with pytest.raises(VoiceProviderError) as caught:
        await provider.finalize(uuid.uuid4())
    assert "ConnectTimeout" in str(caught.value)
    assert SECRET_SENTINEL not in str(caught.value)


async def test_slow_response_tts_times_out(fail_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"read timed out on {SECRET_SENTINEL}")

    _install(monkeypatch, handler)

    provider = OpenAITTSProvider()
    with pytest.raises(VoiceProviderError) as caught:
        async for _ in provider.synthesize(
            "x", language="ar", voice="alloy", generation_id=uuid.uuid4()
        ):
            pass
    assert "ReadTimeout" in str(caught.value)
    assert SECRET_SENTINEL not in str(caught.value)


# ---------------------------------------------------------------------------
# 3. HTTP error
# ---------------------------------------------------------------------------
async def test_http_error_stt_is_sanitised(fail_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "internal error at " + SECRET_SENTINEL})

    _install(monkeypatch, handler)

    provider = OpenAISTTProvider()
    await provider.push(AudioFrame(seq=1, data=b"\x00\x01" * 100, timestamp_ms=0))
    with pytest.raises(VoiceProviderError) as caught:
        await provider.finalize(uuid.uuid4())
    msg = str(caught.value)
    assert "HTTPStatusError" in msg
    assert SECRET_SENTINEL not in msg
    assert "internal error" not in msg  # provider body is not leaked


async def test_http_error_tts_is_sanitised(fail_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "boom at " + SECRET_SENTINEL})

    _install(monkeypatch, handler)

    provider = OpenAITTSProvider()
    with pytest.raises(VoiceProviderError) as caught:
        async for _ in provider.synthesize(
            "x", language="ar", voice="alloy", generation_id=uuid.uuid4()
        ):
            pass
    msg = str(caught.value)
    assert "HTTPStatusError" in msg
    assert SECRET_SENTINEL not in msg
    assert "boom" not in msg


# ---------------------------------------------------------------------------
# 4. circuit-breaker open
# ---------------------------------------------------------------------------
async def test_open_breaker_rejects_before_provider(fail_settings, monkeypatch):
    """When the application's breaker is open, calls are rejected by the
    breaker, not the provider.  The provider never sees the request."""
    from app.core import config as c
    from app.resilience.circuit_breaker import get_breaker

    monkeypatch.setattr(c.settings, "CIRCUIT_BREAKER_ENABLED", True)
    monkeypatch.setattr(c.settings, "CIRCUIT_BREAKER_FAILURE_THRESHOLD", 1)
    monkeypatch.setattr(c.settings, "CIRCUIT_BREAKER_RECOVERY_TIMEOUT", 60.0)

    provider_id = "openai-tts"
    breaker = get_breaker(provider_id)
    # Force it open by recording a failure up to the threshold.
    await breaker._on_failure()
    assert breaker.state == "open"

    reached = {"flag": False}

    def handler(request: httpx.Request) -> httpx.Response:
        reached["flag"] = True
        return httpx.Response(200, content=b"audio")

    _install(monkeypatch, handler)
    provider = OpenAITTSProvider()

    async def tts_call():
        async def gen():
            async for _ in provider.synthesize(
                "x", language="ar", voice="alloy", generation_id=uuid.uuid4()
            ):
                yield b""

        async for _ in gen():
            pass

    # The application's pattern: the breaker guards the external call.
    with pytest.raises(CircuitOpenError):
        await breaker.call(tts_call)

    # The provider was never contacted because the breaker rejected the call.
    assert reached["flag"] is False


async def test_breaker_half_open_allows_probe(fail_settings, monkeypatch):
    """After the recovery window the breaker half-opens and the provider is
    reached; success closes it."""
    from app.core import config as c
    from app.resilience.circuit_breaker import get_breaker

    monkeypatch.setattr(c.settings, "CIRCUIT_BREAKER_ENABLED", True)
    monkeypatch.setattr(c.settings, "CIRCUIT_BREAKER_FAILURE_THRESHOLD", 1)
    monkeypatch.setattr(c.settings, "CIRCUIT_BREAKER_RECOVERY_TIMEOUT", 0.0)

    provider_id = "openai-stt"
    breaker = get_breaker(provider_id)
    await breaker._on_failure()
    assert breaker.state == "open"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "مرحبا", "language": "ar"})

    _install(monkeypatch, handler)
    provider = OpenAISTTProvider()
    await provider.push(AudioFrame(seq=1, data=b"\x00\x01" * 100, timestamp_ms=0))

    result = await breaker.call(lambda: provider.finalize(uuid.uuid4()))
    # The probe went through: the provider returned a transcript.
    assert result is not None and result.text == "مرحبا"
    # Success closed the breaker.
    assert breaker.state == "closed"


# ---------------------------------------------------------------------------
# health() reflects down / error states (used by the /voice readiness surface)
# ---------------------------------------------------------------------------
async def test_health_reports_unhealthy_when_provider_down(fail_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"connect to {SECRET_SENTINEL} failed")

    _install(monkeypatch, handler)
    health = await OpenAISTTProvider().health()
    assert health.healthy is False
    assert SECRET_SENTINEL not in health.detail


async def test_health_reports_unhealthy_on_http_error(fail_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    _install(monkeypatch, handler)
    health = await OpenAITTSProvider().health()
    assert health.healthy is False
    assert health.detail == "http 500"

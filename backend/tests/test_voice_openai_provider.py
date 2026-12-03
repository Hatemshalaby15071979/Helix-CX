"""OpenAI-compatible voice adapters (P5.1 extension).

Offline tests use ``httpx.MockTransport`` through the module's ``_client``
seam, so no network or live provider is required.
"""

from __future__ import annotations

import io
import json
import uuid
import wave

import httpx
import pytest

from app.core.config import settings
from app.resilience.circuit_breaker import CircuitBreaker
from app.voice import providers
from app.voice.providers import (
    AudioFrame,
    OpenAISTTProvider,
    OpenAITTSProvider,
    VoiceConfigError,
    VoiceProviderError,
    build_stt_provider,
    build_tts_provider,
)
from app.voice.tts import TTSService


@pytest.fixture
def voice_settings(monkeypatch):
    monkeypatch.setattr(settings, "VOICE_STT_URL", "http://127.0.0.1:3900/v1")
    monkeypatch.setattr(settings, "VOICE_TTS_URL", "http://127.0.0.1:3900/v1")
    monkeypatch.setattr(settings, "VOICE_STT_MODEL", "whisper-1")
    monkeypatch.setattr(settings, "VOICE_TTS_MODEL", "tts-1")
    monkeypatch.setattr(settings, "VOICE_TTS_VOICE", "alloy")
    monkeypatch.setattr(settings, "VOICE_PROVIDER_API_KEY", "")
    monkeypatch.setattr(settings, "VOICE_STT_SAMPLE_RATE", 16000)
    monkeypatch.setattr(settings, "VOICE_TTS_FORMAT", "wav")
    return settings


def _install(monkeypatch, handler) -> None:
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        providers, "_client", lambda *, timeout: httpx.AsyncClient(transport=transport)
    )


def test_pcm_frames_are_wrapped_in_a_valid_wav(voice_settings):
    pcm = b"\x00\x01" * 800  # 1600 bytes -> 800 samples -> 0.05s at 16kHz
    wav = providers._pcm16_wav(pcm, 16000)
    with wave.open(io.BytesIO(wav), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == 16000
        assert handle.getnframes() == 800
        assert handle.readframes(800) == pcm


async def test_stt_finalize_posts_wav_and_parses_text(voice_settings, monkeypatch):
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["content_type"] = request.headers.get("content-type", "")
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "مرحبا بكم", "language": "ar"})

    _install(monkeypatch, handler)
    provider = OpenAISTTProvider()
    await provider.push(AudioFrame(seq=1, data=b"\x00\x01" * 400, timestamp_ms=0))
    event = await provider.finalize(uuid.uuid4())

    assert seen["path"] == "/v1/audio/transcriptions"
    assert "multipart/form-data" in str(seen["content_type"])
    body = seen["body"]
    assert isinstance(body, bytes)
    assert b"whisper-1" in body
    assert b"RIFF" in body  # WAV container, not raw PCM
    assert event is not None and event.text == "مرحبا بكم"
    assert event.language == "ar"
    assert event.provider == "openai"


async def test_stt_empty_buffer_makes_no_request(voice_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no request expected")

    _install(monkeypatch, handler)
    provider = OpenAISTTProvider()
    assert await provider.finalize(uuid.uuid4()) is None


async def test_stt_provider_error_is_sanitised(voice_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "internal secret text"})

    _install(monkeypatch, handler)
    provider = OpenAISTTProvider()
    await provider.push(AudioFrame(seq=1, data=b"\x00\x01" * 100, timestamp_ms=0))
    with pytest.raises(VoiceProviderError) as caught:
        await provider.finalize(uuid.uuid4())
    assert "secret" not in str(caught.value)
    assert "HTTPStatusError" in str(caught.value)


async def test_tts_streams_audio_with_expected_payload(voice_settings, monkeypatch):
    seen: dict[str, object] = {}
    expected_wav = providers._pcm16_wav(b"\x00\x01" * 80, 16000)

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, content=expected_wav)

    _install(monkeypatch, handler)
    provider = OpenAITTSProvider()
    chunks = [
        chunk
        async for chunk in provider.synthesize(
            "اختبار", language="ar", voice="", generation_id=uuid.uuid4()
        )
    ]

    assert seen["path"] == "/v1/audio/speech"
    payload = seen["payload"]
    assert payload["model"] == "tts-1"
    assert payload["input"] == "اختبار"
    assert payload["voice"] == "alloy"
    assert payload["response_format"] == "wav"
    assert b"".join(chunks) == expected_wav


async def test_tts_empty_body_fails_closed(voice_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"")

    _install(monkeypatch, handler)
    provider = OpenAITTSProvider()
    with pytest.raises(VoiceProviderError):
        async for _ in provider.synthesize(
            "x", language="ar", voice="alloy", generation_id=uuid.uuid4()
        ):
            pass


async def test_tts_empty_body_from_real_adapter_trips_circuit_breaker(voice_settings, monkeypatch):
    from app.voice import tts as tts_module

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"")

    _install(monkeypatch, handler)
    breaker = CircuitBreaker("voice-tts-test-empty")
    monkeypatch.setattr(tts_module, "get_breaker", lambda _: breaker)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_ENABLED", True)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_FAILURE_THRESHOLD", 1)
    service = TTSService(OpenAITTSProvider())

    with pytest.raises(VoiceProviderError, match="no audio"):
        [
            chunk
            async for chunk in service.stream(
                "x",
                language="ar",
                voice="alloy",
                generation_id=uuid.uuid4(),
                is_current=lambda: True,
            )
        ]

    assert breaker.state == "open"


async def test_tts_truncated_wav_from_real_adapter_trips_circuit_breaker(
    voice_settings, monkeypatch
):
    from app.voice import tts as tts_module

    valid_wav = providers._pcm16_wav(b"\x00\x01" * 80, 16000)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=valid_wav[:-4])

    _install(monkeypatch, handler)
    breaker = CircuitBreaker("voice-tts-test-truncated")
    monkeypatch.setattr(tts_module, "get_breaker", lambda _: breaker)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_ENABLED", True)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_FAILURE_THRESHOLD", 1)
    service = TTSService(OpenAITTSProvider())

    with pytest.raises(VoiceProviderError, match="truncated"):
        [
            chunk
            async for chunk in service.stream(
                "x",
                language="ar",
                voice="alloy",
                generation_id=uuid.uuid4(),
                is_current=lambda: True,
            )
        ]

    assert breaker.state == "open"


def test_tts_requires_model_and_voice(voice_settings, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_TTS_MODEL", "")
    with pytest.raises(VoiceConfigError):
        OpenAITTSProvider()
    monkeypatch.setattr(settings, "VOICE_TTS_MODEL", "tts-1")
    monkeypatch.setattr(settings, "VOICE_TTS_VOICE", "")
    with pytest.raises(VoiceConfigError):
        OpenAITTSProvider()


def test_stt_requires_model(voice_settings, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_STT_MODEL", "")
    with pytest.raises(VoiceConfigError):
        OpenAISTTProvider()


async def test_api_key_becomes_bearer_header(voice_settings, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_PROVIDER_API_KEY", "test-key-123")
    seen: dict[str, str] = {}
    valid_wav = providers._pcm16_wav(b"\x00\x01" * 80, 16000)

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization", "")
        return httpx.Response(200, content=valid_wav)

    _install(monkeypatch, handler)
    provider = OpenAITTSProvider()
    async for _ in provider.synthesize(
        "x", language="ar", voice="alloy", generation_id=uuid.uuid4()
    ):
        pass
    assert seen["auth"] == "Bearer test-key-123"


async def test_health_uses_models_endpoint(voice_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"object": "list", "data": []})

    _install(monkeypatch, handler)
    assert (await OpenAISTTProvider().health()).healthy is True
    assert (await OpenAITTSProvider().health()).healthy is True


async def test_health_reports_unhealthy_on_5xx(voice_settings, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    _install(monkeypatch, handler)
    health = await OpenAITTSProvider().health()
    assert health.healthy is False
    assert health.detail == "http 500"


def test_builders_select_openai_adapters(voice_settings, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_STT_PROVIDER", "openai")
    monkeypatch.setattr(settings, "VOICE_TTS_PROVIDER", "openai")
    assert isinstance(build_stt_provider(), OpenAISTTProvider)
    assert isinstance(build_tts_provider(), OpenAITTSProvider)


def test_unknown_provider_is_rejected(voice_settings, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_STT_PROVIDER", "vendor-x")
    with pytest.raises(VoiceConfigError):
        build_stt_provider()

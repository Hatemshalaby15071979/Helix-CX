"""Phase 8 provider readiness: configuration, failure paths, secret safety.

Real-provider acceptance is NOT claimed here. A local stub server exercises the
generic HTTP adapter protocol; external providers remain externally blocked.
"""

from __future__ import annotations

import base64
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.core.config import Settings, settings
from app.voice.providers import (
    DisabledSTTProvider,
    DisabledTTSProvider,
    HTTPSTTProvider,
    HTTPTTSProvider,
    VoiceConfigError,
    VoiceDisabledError,
    VoiceProviderError,
    build_stt_provider,
    build_tts_provider,
)


class _Stub(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if self.path.endswith("/transcribe"):
            self.wfile.write(
                json.dumps({"text": "مرحبا", "language": "ar", "confidence": 0.9}).encode()
            )
        else:
            audio = base64.b64encode(b"RIFFfake-audio").decode()
            self.wfile.write(json.dumps({"audio_b64": audio}).encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def stub_server():
    srv = HTTPServer(("127.0.0.1", 0), _Stub)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    thread.join(timeout=3)


def test_default_providers_are_disabled_and_fail_closed(monkeypatch):
    monkeypatch.setattr(settings, "VOICE_STT_PROVIDER", "disabled")
    monkeypatch.setattr(settings, "VOICE_TTS_PROVIDER", "disabled")
    assert isinstance(build_stt_provider(), DisabledSTTProvider)
    assert isinstance(build_tts_provider(), DisabledTTSProvider)
    with pytest.raises(VoiceDisabledError):
        import asyncio

        asyncio.run(build_stt_provider().push(None))


def test_unsupported_provider_rejected(monkeypatch):
    monkeypatch.setattr(settings, "VOICE_STT_PROVIDER", "arbitrary-vendor")
    with pytest.raises(VoiceConfigError):
        build_stt_provider()


def test_provider_missing_endpoint_fails_configuration(monkeypatch):
    monkeypatch.setattr(settings, "VOICE_STT_PROVIDER", "http")
    monkeypatch.setattr(settings, "VOICE_STT_URL", "")
    with pytest.raises(VoiceConfigError):
        build_stt_provider()


def test_production_config_requires_provider_and_data_policy():
    base = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": "x" * 40,
        "THROTTLE_ACCOUNT_KEY_SECRET": "y" * 40,
        "TENANT_CONTEXT_HMAC_SECRET": "ab" * 32,
        "REDIS_URL": "redis://redis:6379/0",
        "DATABASE_URL": "postgresql+asyncpg://user:pass@db.internal:5432/app",
        "DEBUG": False,
        "BACKEND_CORS_ORIGINS": ["https://example.com"],
        "API_RATE_LIMIT_ENABLED": True,
        "API_RATE_LIMIT_FAILURE_POLICY": "fail_closed",
        "CIRCUIT_BREAKER_ENABLED": True,
        "METRICS_ENABLED": True,
        "METRICS_REQUIRE_AUTH": True,
        "METRICS_AUTH_TOKEN": "m" * 48,
        "OTEL_ENABLED": True,
    }
    with pytest.raises(ValueError):
        Settings(**base, VOICE_ENABLED=True)
    with pytest.raises(ValueError):
        Settings(
            **base,
            VOICE_ENABLED=True,
            VOICE_STT_PROVIDER="http",
            VOICE_TTS_PROVIDER="http",
            VOICE_STT_URL="http://stt.internal",
            VOICE_TTS_URL="http://tts.internal",
        )
    cfg = Settings(
        **base,
        VOICE_ENABLED=True,
        VOICE_STT_PROVIDER="http",
        VOICE_TTS_PROVIDER="http",
        VOICE_STT_URL="https://stt.internal",
        VOICE_TTS_URL="https://tts.internal",
        VOICE_DATA_REGION="eu",
        VOICE_PROVIDER_RETENTION_POLICY="no-retention",
    )
    assert cfg.VOICE_ENABLED is True


@pytest.mark.asyncio
async def test_local_stub_http_stt_and_tts_protocol(stub_server, monkeypatch):
    """Genuine HTTP round-trip against a LOCAL STUB — not a real provider."""
    monkeypatch.setattr(settings, "VOICE_STT_URL", stub_server)
    monkeypatch.setattr(settings, "VOICE_TTS_URL", stub_server)
    monkeypatch.setattr(settings, "VOICE_STT_MODEL", "stub-model")
    monkeypatch.setattr(settings, "VOICE_TTS_MODEL", "stub-model")
    monkeypatch.setattr(settings, "VOICE_DATA_REGION", "local")
    monkeypatch.setattr(settings, "VOICE_PROVIDER_RETENTION_POLICY", "none")

    stt = HTTPSTTProvider()
    await stt.push(
        __import__("app.voice.providers", fromlist=["AudioFrame"]).AudioFrame(
            seq=1, data=b"\x00\x00", timestamp_ms=0
        )
    )
    event = await stt.finalize(__import__("uuid").uuid4())
    assert event and event.text == "مرحبا" and event.language == "ar"
    assert (await stt.health()).healthy is True

    tts = HTTPTTSProvider()
    chunks = [
        c
        async for c in tts.synthesize(
            "answer", language="ar", voice="", generation_id=__import__("uuid").uuid4()
        )
    ]
    assert chunks and chunks[0].startswith(b"RIFF")
    assert (await tts.health()).healthy is True


def test_provider_check_exposes_no_secret_values():
    from evaluation.multi_agent.provider_check import provider_report

    report = provider_report()
    text = json.dumps(report)
    secret = os.environ.get("DASHSCOPE_API_KEY", "")
    if secret:
        assert secret not in text
    # Availability depends on the environment; assert only that no secret leaks.
    assert isinstance(report["real_provider_evaluation_available"], bool)


@pytest.mark.asyncio
async def test_provider_failure_is_classified_without_secret_leakage(stub_server, monkeypatch):
    """A failed provider call must not echo URLs, keys or raw exception bodies."""
    monkeypatch.setattr(settings, "VOICE_TTS_URL", stub_server + "-invalid")
    monkeypatch.setattr(settings, "VOICE_TTS_MODEL", "m")
    tts = HTTPTTSProvider()
    with pytest.raises(VoiceProviderError) as exc:
        async for _ in tts.synthesize(
            "x", language="ar", voice="", generation_id=__import__("uuid").uuid4()
        ):
            pass
    text = str(exc.value)
    assert "Traceback" not in text
    assert stub_server not in text
    assert os.environ.get("DASHSCOPE_API_KEY", "unset") not in text

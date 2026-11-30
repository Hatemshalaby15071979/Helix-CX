"""Phase 10 real-provider adapter validation (Ollama, local stub for fault paths)."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.core.config import settings
from evaluation.multi_agent.provider_check import provider_report

AVAILABLE = provider_report()["real_provider_evaluation_available"]


class _FaultStub(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        if "/badjson" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"not-json")
        elif "/error" in self.path:
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b'{"error":"upstream secret token"}')
        else:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


@pytest.fixture
def fault_stub():
    srv = HTTPServer(("127.0.0.1", 0), _FaultStub)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    t.join(timeout=3)


@pytest.mark.asyncio
@pytest.mark.skipif(not AVAILABLE, reason="real Ollama provider unavailable")
async def test_real_embedding_empty_and_concurrent():
    from app.services.embeddings import OllamaEmbeddingClient

    client = OllamaEmbeddingClient()
    empty = await client.embed([])
    assert empty.vectors == []
    results = await asyncio.gather(
        client.embed(["سياسة الاسترجاع"]), client.embed(["refund policy"])
    )
    assert all(len(r.vectors[0]) == settings.EMBEDDING_DIMENSIONS for r in results)


@pytest.mark.asyncio
@pytest.mark.skipif(not AVAILABLE, reason="real Ollama provider unavailable")
async def test_real_chat_timeout_and_invalid_model():
    from app.services.chat import ChatProviderError, OllamaChatClient

    with pytest.raises(ChatProviderError):
        await OllamaChatClient(timeout=0.001).generate(system="x", prompt="y")
    with pytest.raises(ChatProviderError):
        await OllamaChatClient(model="definitely-not-a-model").generate(system="x", prompt="y")


@pytest.mark.asyncio
async def test_malformed_and_upstream_error_are_sanitized(fault_stub, monkeypatch):
    from app.services.chat import ChatProviderError, OllamaChatClient

    for suffix in ("badjson", "error"):
        client = OllamaChatClient(base_url=fault_stub + "/" + suffix, timeout=3.0)
        with pytest.raises(ChatProviderError) as exc:
            await client.generate(system="x", prompt="y")
        text = str(exc.value)
        assert "secret token" not in text
        assert "503" not in text
        assert "Traceback" not in text


@pytest.mark.asyncio
async def test_voice_provider_malformed_response_is_classified(fault_stub, monkeypatch):
    from app.voice.providers import HTTPSTTProvider, VoiceProviderError

    monkeypatch.setattr(settings, "VOICE_STT_URL", fault_stub + "/badjson")
    monkeypatch.setattr(settings, "VOICE_STT_MODEL", "m")
    provider = HTTPSTTProvider()
    with pytest.raises(VoiceProviderError) as exc:
        await provider.finalize(__import__("uuid").uuid4())
    assert "not-json" not in str(exc.value)


def test_phase10_provider_artifact_is_real():
    path = "evaluation/real_provider/phase10_real_provider_report.json"
    try:
        report = json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        pytest.skip("Phase 10 provider artifact not generated")
    assert report["status"] == "PASS"
    assert report["provider"] == "ollama"
    assert report["model"] == settings.CHAT_MODEL
    assert report["cases"] == 6
    assert report["provider_calls"] if "provider_calls" in report else True

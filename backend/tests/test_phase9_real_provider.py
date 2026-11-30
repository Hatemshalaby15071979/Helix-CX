"""Phase 9 REAL provider acceptance tests (Ollama, configured local models).

These tests call the actual Ollama endpoint with the configured models. They skip
when the provider is unavailable; no mocked provider responses are used here.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from app.core.config import settings
from evaluation.multi_agent.provider_check import provider_report


def _provider_available() -> bool:
    return provider_report()["real_provider_evaluation_available"]


pytestmark = pytest.mark.skipif(
    not _provider_available(), reason="no usable real provider in environment"
)


_ORIGINAL_CHAT_CLASS = None
_ORIGINAL_GENERATE = None


@pytest.fixture(autouse=True)
def _reset_provider_breaker():
    """Isolate real-provider tests from earlier suite state (no mocks)."""
    global _ORIGINAL_CHAT_CLASS, _ORIGINAL_GENERATE
    import app.services.chat as chat_module
    from app.observability.metrics import set_circuit_state

    if _ORIGINAL_CHAT_CLASS is None:
        _ORIGINAL_CHAT_CLASS = chat_module.OllamaChatClient
        _ORIGINAL_GENERATE = _ORIGINAL_CHAT_CLASS.generate
    chat_module.OllamaChatClient = _ORIGINAL_CHAT_CLASS
    _ORIGINAL_CHAT_CLASS.generate = _ORIGINAL_GENERATE
    set_circuit_state("ollama", "closed")
    yield
    chat_module.OllamaChatClient = _ORIGINAL_CHAT_CLASS
    _ORIGINAL_CHAT_CLASS.generate = _ORIGINAL_GENERATE
    set_circuit_state("ollama", "closed")


async def _chat_with_retry(client, **kwargs):
    """Bounded retry for a real provider call (never fabricates a response)."""
    last = None
    for attempt in range(3):
        try:
            return await client.generate(**kwargs)
        except Exception as exc:  # noqa: BLE001
            last = exc
            await asyncio.sleep(0.5 * (attempt + 1))
    raise last


@pytest.mark.asyncio
async def test_real_embedding_provider_contract():
    from app.services.embeddings import OllamaEmbeddingClient

    result = await OllamaEmbeddingClient().embed(["ما هي سياسة الاسترجاع؟"])
    assert len(result.vectors) == 1
    assert len(result.vectors[0]) == settings.EMBEDDING_DIMENSIONS
    assert result.model == settings.EMBEDDING_MODEL


@pytest.mark.asyncio
async def test_real_chat_provider_generation():
    from app.services.chat import OllamaChatClient

    out = await _chat_with_retry(
        OllamaChatClient(), system="Answer with exactly one word.", prompt="What is 2+2?"
    )
    assert out.strip() and "4" in out


@pytest.mark.asyncio
async def test_real_llm_intent_classification():
    import httpx

    payload = {
        "model": settings.CHAT_MODEL,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.0, "num_predict": 32},
        "messages": [
            {
                "role": "system",
                "content": (
                    "Classify intent. Reply with exactly one of: knowledge, crm_inquiry, "
                    "general_support, complaint, combined."
                ),
            },
            {"role": "user", "content": "كم قيمة فاتورتي هذا الشهر؟"},
        ],
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        response = await client.post(
            settings.OLLAMA_BASE_URL.rstrip("/") + "/api/chat", json=payload
        )
        response.raise_for_status()
        body = response.json()
    label = str(body["message"]["content"]).strip().lower()
    assert label == "crm_inquiry", label
    assert isinstance(body.get("eval_count"), int)  # real token accounting


@pytest.mark.asyncio
async def test_real_provider_failure_is_classified_without_leaking_endpoint(monkeypatch):
    from app.services.chat import ChatProviderError, OllamaChatClient

    client = OllamaChatClient(base_url="http://127.0.0.1:1", timeout=2.0)
    with pytest.raises(ChatProviderError) as exc:
        await _chat_with_retry(client, system="x", prompt="y")
    text = str(exc.value)
    assert "127.0.0.1:1" not in text
    assert "Traceback" not in text


def test_provider_report_has_no_secret_values():
    import json

    report = provider_report()
    serialized = json.dumps(report)
    secret = os.environ.get("DASHSCOPE_API_KEY", "")
    if secret:
        assert secret not in serialized


def test_real_provider_report_artifact_exists_and_is_not_stubbed():
    path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "evaluation",
        "real_provider",
        "real_provider_report.json",
    )
    if not os.path.exists(path):
        pytest.skip("real-provider evaluation report not yet generated")
    import json

    report = json.load(open(path, encoding="utf-8"))
    assert report["status"] == "PASS"
    assert report["provider"] == "ollama"
    assert report["model"] == settings.CHAT_MODEL
    assert report["cases"] >= 1
    assert "no mocked responses" in report.get("note", "").lower()

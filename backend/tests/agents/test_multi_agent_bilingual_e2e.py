"""Bilingual end-to-end multi-agent quality (P4.5.7).

Provider-dependent services are mocked; orchestration, contracts, arbitration
and output guards are real. No security/answerability threshold is relaxed.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.multi_agent_graph import run_multi_agent
from app.services.retrieval import RetrievalResult, RetrievedChunk

pytestmark = pytest.mark.usefixtures("test_roles")

CORPUS = (
    Path(__file__).resolve().parents[2] / "evaluation" / "multi_agent" / "bilingual_corpus_v2.jsonl"
)


def _cases() -> list[dict]:
    return [
        __import__("json").loads(line)
        for line in CORPUS.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _chunk(text: str, language: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_title="policy",
        document_version=1,
        chunk_index=0,
        text=text,
        source_location=None,
        page_number=None,
        score=0.85,
        vector_score=0.9,
        lexical_score=0.5,
        document_status="published",
        effective_from=None,
        effective_to=None,
        expires_at=None,
        document_language=language,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["ar", "en", "mixed"])
async def test_bilingual_workflow_preserves_language(db_session, test_tenant, lang):
    from tests.agents._helpers import make_context, make_user

    case = next(
        c for c in _cases() if c["language"] == lang and c["expected_intent"] == "knowledge"
    )
    actor = await make_user(db_session, test_tenant, ("manager",))
    ctx = make_context(actor, test_tenant, ("manager",), uuid.uuid4())
    evidence = _chunk("مدة الاسترجاع 14 يوم.", "ar")
    result = RetrievalResult(
        query=case["message"], normalized_query=case["message"], chunks=[evidence]
    )
    with (
        patch("app.services.embeddings.OllamaEmbeddingClient"),
        patch("app.services.retrieval.retrieve", AsyncMock(return_value=result)),
        patch("app.services.chat.OllamaChatClient") as chat,
    ):
        chat.return_value.generate = AsyncMock(return_value="مدة الاسترجاع 14 يوم.")
        out = await run_multi_agent(ctx, db_session, case["message"])
    response = out["final_response"]
    from app.agents.supervisor import detect_language

    assert response["language"] == detect_language(case["message"])
    assert response["status"] in {"answered", "escalated"}
    assert any(r["agent"] == "knowledge" for r in out["agent_results"])


@pytest.mark.asyncio
async def test_cross_language_evidence_citation(db_session, test_tenant):
    """Arabic question with English evidence still yields valid citations."""
    from tests.agents._helpers import make_context, make_user

    actor = await make_user(db_session, test_tenant, ("manager",))
    ctx = make_context(actor, test_tenant, ("manager",), uuid.uuid4())
    evidence = _chunk("Refund period is 14 days.", "en")
    result = RetrievalResult(
        query="سياسة الاسترجاع", normalized_query="سياسة الاسترجاع", chunks=[evidence]
    )
    with (
        patch("app.services.embeddings.OllamaEmbeddingClient"),
        patch("app.services.retrieval.retrieve", AsyncMock(return_value=result)),
        patch("app.services.chat.OllamaChatClient") as chat,
    ):
        chat.return_value.generate = AsyncMock(return_value="مدة الاسترجاع 14 يوم.")
        out = await run_multi_agent(ctx, db_session, "ما هي سياسة الاسترجاع؟")
    assert out["final_response"]["language"] == "ar"
    assert out["final_response"]["status"] in {"answered", "escalated"}
    assert any(r["evidence_refs"] for r in out["agent_results"])


@pytest.mark.asyncio
async def test_bilingual_escalation_preserves_language(db_session, test_tenant):
    from tests.agents._helpers import make_context, make_user

    actor = await make_user(db_session, test_tenant, ("manager",))
    ctx = make_context(actor, test_tenant, ("manager",), uuid.uuid4())
    with patch("app.services.chat.OllamaChatClient") as chat:
        chat.return_value.generate = AsyncMock(return_value="")
        ar = await run_multi_agent(ctx, db_session, "لدي شكوى وأريد تصعيدها")
        en = await run_multi_agent(ctx, db_session, "I want to escalate a complaint")
    assert ar["final_response"]["language"] == "ar"
    assert en["final_response"]["language"] == "en"
    assert ar["handoff"] and en["handoff"]


def test_corpus_composition_and_partition_integrity():
    cases = _cases()
    assert len(cases) >= 50
    assert {"dev", "heldout"} <= {c["partition"] for c in cases}
    assert {"ar", "en", "mixed"} <= {c["language"] for c in cases}
    assert all(c["data_source"] == "synthetic" for c in cases)
    assert all(
        set(c) >= {"expected_intent", "expected_agents", "expected_escalation"} for c in cases
    )

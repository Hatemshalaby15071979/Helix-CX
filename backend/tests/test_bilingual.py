"""Tests for cross-lingual query handling.

The corpus is Arabic. These tests pin the two changes that make an English or
mixed question work: known English terms are translated into the corpus's
Arabic vocabulary, and coverage is measured on that Arabic form rather than on
English words the index can never contain.

Note: Vector retrieval tests require PostgreSQL with pgvector extension.
These tests are automatically skipped when running against SQLite.
"""

from __future__ import annotations

import os
import uuid

import pytest

from app.models import Tenant
from app.services.answerability import assess_answerability
from app.services.bilingual import embedding_text, translate_query
from app.services.ingestion import ingest_document
from app.services.retrieval import retrieve
from tests.fakes import BagOfWordsEmbedder

# Skip all retrieval tests on SQLite (no pgvector support)
_IS_SQLITE = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:").startswith(
    "sqlite"
)
skip_if_sqlite = pytest.mark.skipif(_IS_SQLITE, reason="pgvector feature requires PostgreSQL")

POLICY = (
    "سياسة الاسترجاع: يمكن للعميل إرجاع المنتج خلال 14 يومًا من الاستلام. الاسترجاع مجاني للعملاء."
)


class TestTranslation:
    def test_known_terms_are_translated(self) -> None:
        assert "استرجاع" in translate_query("What is the refund policy?")

    def test_unknown_terms_are_kept(self) -> None:
        assert "zurich" in translate_query("office in zurich")

    def test_arabic_is_unchanged(self) -> None:
        query = "ما هي سياسة الاسترجاع؟"
        assert translate_query(query) == query
        assert embedding_text(query) == query

    def test_embedding_text_keeps_both_languages(self) -> None:
        text = embedding_text("refund")
        assert "refund" in text
        assert "استرجاع" in text

    def test_translation_is_case_insensitive(self) -> None:
        assert translate_query("REFUND") == translate_query("refund")


async def _seed(db_session, name: str) -> Tenant:
    tenant = Tenant(
        name=name,
        domain=f"{name.lower()}-{uuid.uuid4().hex[:6]}.example",
        email=f"{name.lower()}-{uuid.uuid4().hex[:6]}@example.com",
        is_active=True,
        settings={},
    )
    db_session.add(tenant)
    await db_session.commit()
    await ingest_document(
        db_session,
        tenant_id=tenant.id,
        created_by=None,
        filename="policy.txt",
        data=POLICY.encode(),
        title="سياسة الاسترجاع",
        embedder=BagOfWordsEmbedder(),
    )
    return tenant


@skip_if_sqlite
async def test_english_query_retrieves_the_arabic_document(db_session) -> None:
    tenant = await _seed(db_session, "Bilingual")
    result = await retrieve(
        db_session,
        tenant_id=tenant.id,
        query="What is the refund policy?",
        embedder=BagOfWordsEmbedder(),
    )
    assert result.chunks, "english query returned no chunks"
    assert result.chunks[0].document_title == "سياسة الاسترجاع"
    assert result.translated_query != result.query


@skip_if_sqlite
async def test_english_query_now_has_lexical_support(db_session) -> None:
    """The lexical arm and coverage fire on the translated query.

    The final SUFFICIENT decision also needs a vector score the hashed test
    embedder cannot produce; that half is measured against the real provider in
    ``scripts/eval/results/rag_eval_f035_after.json``.
    """
    tenant = await _seed(db_session, "Bilingual2")
    result = await retrieve(
        db_session,
        tenant_id=tenant.id,
        query="What is the refund policy?",
        embedder=BagOfWordsEmbedder(),
    )
    decision = assess_answerability(result)
    assert decision.signals.coverage >= 0.6, decision.signals
    assert decision.signals.lexical > 0, decision.signals


@skip_if_sqlite
async def test_mixed_query_fillers_do_not_dilute_coverage(db_session) -> None:
    tenant = await _seed(db_session, "Bilingual3")
    result = await retrieve(
        db_session,
        tenant_id=tenant.id,
        query="أحتاج معلومات عن سياسة الاسترجاع please",
        embedder=BagOfWordsEmbedder(),
    )
    decision = assess_answerability(result)
    assert decision.signals.coverage >= 0.6, decision.signals
    assert decision.reason != "no_lexical_support"

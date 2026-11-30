"""Retrieval, citation and model-registry tests.

Note: Vector retrieval tests require PostgreSQL with pgvector extension.
These tests are automatically skipped when running against SQLite.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest

from app.models import Tenant
from app.services.answerability import assess_answerability
from app.services.citations import (
    CitationRef,
    citations_from_retrieval,
    validate_citations,
)
from app.services.embeddings import ProviderContract
from app.services.ingestion import ingest_document
from app.services.model_registry import (
    active_model,
    register_contract,
    stale_chunk_count,
)
from app.services.retrieval import RetrievalFilters, retrieve
from tests.fakes import DeterministicEmbedder

# Skip all retrieval tests on SQLite (no pgvector support)
_IS_SQLITE = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:").startswith(
    "sqlite"
)
skip_if_sqlite = pytest.mark.skipif(_IS_SQLITE, reason="pgvector feature requires PostgreSQL")


async def _ingest(session, tenant, text: str, name: str = "policy.txt"):
    return await ingest_document(
        session,
        tenant_id=tenant.id,
        created_by=None,
        filename=name,
        data=text.encode("utf-8"),
        embedder=DeterministicEmbedder(),
    )


async def _second_tenant(session) -> Tenant:
    tenant = Tenant(
        name="Other Tenant",
        domain=f"other-{uuid.uuid4().hex[:8]}.example",
        email=f"admin-{uuid.uuid4().hex[:8]}@other.example",
        is_active=True,
        settings={},
    )
    session.add(tenant)
    await session.commit()
    return tenant


@pytest.mark.usefixtures("test_roles")
class TestRetrievalIsolation:
    @skip_if_sqlite
    async def test_returns_only_callers_tenant(self, db_session, test_tenant) -> None:
        other = await _second_tenant(db_session)
        mine = await _ingest(db_session, test_tenant, "سياسة الاسترجاع خلال 14 يومًا.")
        theirs = await _ingest(db_session, other, "سياسة الاسترجاع سرية للغير.")

        result = await retrieve(
            db_session,
            tenant_id=test_tenant.id,
            query="سياسة الاسترجاع",
            embedder=DeterministicEmbedder(),
        )
        assert result.chunks
        document_ids = {chunk.document_id for chunk in result.chunks}
        assert mine.document.id in document_ids
        assert theirs.document.id not in document_ids

    @skip_if_sqlite
    async def test_archived_document_is_not_retrieved(self, db_session, test_tenant) -> None:
        first = await _ingest(db_session, test_tenant, "النسخة الأولى من السياسة.")
        await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename="policy-v2.txt",
            data="النسخة الثانية من السياسة بعد التحديث.".encode(),
            supersedes_id=first.document.id,
            embedder=DeterministicEmbedder(),
        )
        result = await retrieve(
            db_session,
            tenant_id=test_tenant.id,
            query="السياسة",
            embedder=DeterministicEmbedder(),
        )
        assert first.document.id not in {c.document_id for c in result.chunks}

    @skip_if_sqlite
    async def test_empty_corpus_is_insufficient(self, db_session, test_tenant) -> None:
        result = await retrieve(
            db_session,
            tenant_id=test_tenant.id,
            query="أي شيء",
            embedder=DeterministicEmbedder(),
        )
        assert result.chunks == []
        assert assess_answerability(result).sufficient is False

    @skip_if_sqlite
    async def test_language_filter_excludes_english(self, db_session, test_tenant) -> None:
        await _ingest(db_session, test_tenant, "Refund policy within 14 days.")
        result = await retrieve(
            db_session,
            tenant_id=test_tenant.id,
            query="refund policy",
            embedder=DeterministicEmbedder(),
            filters=RetrievalFilters(language="ar"),
        )
        assert result.chunks == []

    @skip_if_sqlite
    async def test_expired_document_is_excluded(self, db_session, test_tenant) -> None:
        outcome = await _ingest(db_session, test_tenant, "سياسة منتهية الصلاحية.")
        outcome.document.expires_at = datetime(2000, 1, 1, tzinfo=UTC)
        await db_session.commit()

        result = await retrieve(
            db_session,
            tenant_id=test_tenant.id,
            query="سياسة",
            embedder=DeterministicEmbedder(),
        )
        assert outcome.document.id not in {c.document_id for c in result.chunks}


class TestCitations:
    @skip_if_sqlite
    async def test_retrieval_citations_carry_provenance(self, db_session, test_tenant) -> None:
        await _ingest(db_session, test_tenant, "سياسة الاسترجاع خلال 14 يومًا.")
        result = await retrieve(
            db_session,
            tenant_id=test_tenant.id,
            query="الاسترجاع",
            embedder=DeterministicEmbedder(),
        )
        citations = citations_from_retrieval(result)
        assert citations
        for citation in citations:
            assert citation.document_id
            assert citation.chunk_id
            assert citation.document_version == 1
            assert citation.source_location
            assert citation.excerpt

    @skip_if_sqlite
    async def test_valid_ref_resolves(self, db_session, test_tenant) -> None:
        outcome = await _ingest(db_session, test_tenant, "سياسة الاسترجاع.")
        chunk = outcome.chunks[0]
        validation = await validate_citations(
            db_session,
            tenant_id=test_tenant.id,
            refs=[CitationRef(document_id=outcome.document.id, chunk_id=chunk.id)],
        )
        assert validation.all_valid
        assert validation.valid[0].chunk_id == chunk.id

    @skip_if_sqlite
    async def test_foreign_chunk_is_rejected(self, db_session, test_tenant) -> None:
        other = await _second_tenant(db_session)
        theirs = await _ingest(db_session, other, "محتوى سري.")
        chunk = theirs.chunks[0]
        validation = await validate_citations(
            db_session,
            tenant_id=test_tenant.id,
            refs=[CitationRef(document_id=theirs.document.id, chunk_id=chunk.id)],
        )
        assert not validation.all_valid
        assert validation.rejected

    @skip_if_sqlite
    async def test_mismatched_document_is_rejected(self, db_session, test_tenant) -> None:
        outcome = await _ingest(db_session, test_tenant, "سياسة الاسترجاع.")
        chunk = outcome.chunks[0]
        validation = await validate_citations(
            db_session,
            tenant_id=test_tenant.id,
            refs=[CitationRef(document_id=uuid.uuid4(), chunk_id=chunk.id)],
        )
        assert not validation.all_valid

    @skip_if_sqlite
    async def test_unknown_chunk_is_rejected(self, db_session, test_tenant) -> None:
        validation = await validate_citations(
            db_session,
            tenant_id=test_tenant.id,
            refs=[CitationRef(document_id=uuid.uuid4(), chunk_id=uuid.uuid4())],
        )
        assert validation.rejected


class TestModelRegistry:
    async def test_first_registration(self, db_session) -> None:
        contract = ProviderContract(
            model="nomic-embed-text:latest",
            dimensions=768,
            family="nomic-bert",
            provider_version="0.5.0",
        )
        change = await register_contract(db_session, contract)
        assert change.changed is True
        assert change.reason == "first registration"
        assert change.record.is_active

    async def test_same_contract_is_not_a_change(self, db_session) -> None:
        contract = ProviderContract(
            model="nomic-embed-text:latest", dimensions=768, provider_version="0.5.0"
        )
        await register_contract(db_session, contract)
        second = await register_contract(db_session, contract)
        assert second.changed is False

    async def test_version_change_deactivates_old(self, db_session) -> None:
        old = ProviderContract(
            model="nomic-embed-text:latest", dimensions=768, provider_version="0.5.0"
        )
        new = ProviderContract(
            model="nomic-embed-text:latest", dimensions=768, provider_version="0.6.0"
        )
        await register_contract(db_session, old)
        change = await register_contract(db_session, new)
        assert change.changed is True
        assert change.reason == "provider version changed"
        active = await active_model(db_session, "nomic-embed-text:latest")
        assert active is not None
        assert active.provider_version == "0.6.0"

    async def test_dimension_change_is_detected(self, db_session) -> None:
        await register_contract(
            db_session,
            ProviderContract(model="m", dimensions=768, provider_version="1"),
        )
        change = await register_contract(
            db_session,
            ProviderContract(model="m", dimensions=1024, provider_version="1"),
        )
        assert change.changed is True
        assert change.reason == "dimensions changed"

    async def test_stale_chunk_count(self, db_session, test_tenant) -> None:
        await _ingest(db_session, test_tenant, "سياسة الاسترجاع.")
        change = await register_contract(
            db_session,
            ProviderContract(
                model="deterministic-test",
                dimensions=768,
                provider_version="deterministic-test/1",
            ),
        )
        stale = await stale_chunk_count(db_session, change.record, tenant_id=test_tenant.id)
        assert stale == 0

"""Tests for the ingestion state machine, versioning and failure handling.

These run against the configured test database. They assert the invariants the
directive calls out: no publication on failure, tenant-stamped chunks, and
idempotent re-upload.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.models import Document, DocumentChunk, IngestionStatus
from app.services import ingestion as ingestion_module
from app.services.extraction import UnsupportedFormatError
from app.services.ingestion import (
    IngestionTransitionError,
    ingest_document,
    reprocess_document,
    transition,
)
from tests.fakes import DeterministicEmbedder, FailingEmbedder


def _txt(text: str) -> tuple[bytes, str]:
    return text.encode("utf-8"), "policy.txt"


async def _chunks(session, document_id: uuid.UUID) -> list[DocumentChunk]:
    rows = await session.execute(
        select(DocumentChunk).where(DocumentChunk.document_id == document_id)
    )
    return list(rows.scalars())


class TestTransition:
    def test_legal_forward_move(self) -> None:
        document = Document(ingestion_status=IngestionStatus.RECEIVED.value)
        transition(document, IngestionStatus.VALIDATED)
        assert document.ingestion_status == "validated"

    def test_illegal_skip_is_rejected(self) -> None:
        document = Document(ingestion_status=IngestionStatus.RECEIVED.value)
        with pytest.raises(IngestionTransitionError):
            transition(document, IngestionStatus.CHUNKED)

    def test_published_cannot_fail(self) -> None:
        document = Document(ingestion_status=IngestionStatus.PUBLISHED.value)
        with pytest.raises(IngestionTransitionError):
            transition(document, IngestionStatus.FAILED)


class TestSuccessfulIngestion:
    async def test_publishes_with_chunks(self, db_session, test_tenant) -> None:
        data, name = _txt(
            "سياسة الاسترجاع تسمح بإرجاع المنتج خلال 14 يومًا. "
            "يجب أن يكون المنتج بحالته الأصلية. "
            "الاسترجاع مجاني للعملاء."
        )
        outcome = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=data,
            embedder=DeterministicEmbedder(),
        )
        assert outcome.published, outcome.error
        document = outcome.document
        assert document.ingestion_status == "published"
        assert document.status == "published"
        assert document.chunk_count > 0
        assert document.content_hash is not None
        assert document.storage_key is not None

        chunks = await _chunks(db_session, document.id)
        assert len(chunks) == document.chunk_count
        for chunk in chunks:
            assert chunk.tenant_id == test_tenant.id
            assert chunk.document_version == 1
            assert chunk.is_embedded is True
            assert chunk.embedding is not None
            assert chunk.embedding_dimensions == 768
            assert chunk.normalized_text
            assert chunk.source_location

    async def test_normalised_text_is_search_form(self, db_session, test_tenant) -> None:
        data, name = _txt("يُرجى إرسال نسخة من الهوية.")
        outcome = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=data,
            embedder=DeterministicEmbedder(),
        )
        chunks = await _chunks(db_session, outcome.document.id)
        assert "يرجي" in chunks[0].normalized_text


class TestFailureHandling:
    async def test_embedding_failure_never_publishes(
        self, db_session, test_tenant, monkeypatch
    ) -> None:
        monkeypatch.setattr(ingestion_module, "_EMBED_BACKOFF_SECONDS", 0)
        data, name = _txt("سياسة الاسترجاع خلال 14 يومًا.")
        outcome = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=data,
            embedder=FailingEmbedder(),
        )
        assert outcome.failed
        assert outcome.document.ingestion_status == "failed"
        assert outcome.document.status == "draft"
        assert outcome.document.failure_stage == "embedded"
        assert outcome.document.error_message

    async def test_extraction_failure_never_publishes(self, db_session, test_tenant) -> None:
        data, name = _txt("   \n\t  ")
        outcome = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=data,
            embedder=DeterministicEmbedder(),
        )
        assert outcome.failed
        assert outcome.document.failure_stage == "extracted"
        assert outcome.document.chunk_count == 0

    async def test_unsupported_type_raises_before_row(self, db_session, test_tenant) -> None:
        before = await db_session.scalar(select(func.count()).select_from(Document))
        with pytest.raises(UnsupportedFormatError):
            await ingest_document(
                db_session,
                tenant_id=test_tenant.id,
                created_by=None,
                filename="payload.exe",
                data=b"MZ\x90\x00",
                embedder=DeterministicEmbedder(),
            )
        after = await db_session.scalar(select(func.count()).select_from(Document))
        assert after == before

    async def test_reprocess_recovers_failed_document(
        self, db_session, test_tenant, monkeypatch
    ) -> None:
        monkeypatch.setattr(ingestion_module, "_EMBED_BACKOFF_SECONDS", 0)
        data, name = _txt("سياسة الاسترجاع خلال 14 يومًا.")
        failed = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=data,
            embedder=FailingEmbedder(),
        )
        assert failed.failed

        recovered = await reprocess_document(
            db_session, failed.document, embedder=DeterministicEmbedder()
        )
        assert recovered.published, recovered.error
        assert recovered.document.chunk_count > 0


class TestIdempotencyAndVersioning:
    async def test_same_bytes_is_idempotent(self, db_session, test_tenant) -> None:
        data, name = _txt("سياسة الاسترجاع خلال 14 يومًا.")
        first = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=data,
            embedder=DeterministicEmbedder(),
        )
        second = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=data,
            embedder=DeterministicEmbedder(),
        )
        assert second.duplicate is True
        assert second.document.id == first.document.id

    async def test_supersedes_creates_new_version(self, db_session, test_tenant) -> None:
        data, name = _txt("النسخة الأولى من السياسة.")
        first = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=data,
            embedder=DeterministicEmbedder(),
        )
        new_data, _ = _txt("النسخة الثانية من السياسة بعد التحديث.")
        second = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=new_data,
            supersedes_id=first.document.id,
            embedder=DeterministicEmbedder(),
        )
        assert second.published
        assert second.document.version == 2
        assert second.document.previous_version_id == first.document.id

        await db_session.refresh(first.document)
        assert first.document.status == "archived"


class TestTenantStamping:
    async def test_every_chunk_carries_tenant(self, db_session, test_tenant) -> None:
        data, name = _txt("جملة أولى. جملة ثانية. جملة ثالثة.")
        outcome = await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename=name,
            data=data,
            embedder=DeterministicEmbedder(),
        )
        chunks = await _chunks(db_session, outcome.document.id)
        assert chunks
        assert {chunk.tenant_id for chunk in chunks} == {test_tenant.id}

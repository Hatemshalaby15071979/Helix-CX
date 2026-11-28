"""Document ingestion: validation → extraction → normalisation → chunking →
embedding → indexing → publication.

The state machine is explicit and monotonic. Every stage is persisted before
the next begins, so a crash leaves an accurate ``ingestion_status`` rather than
a document that looks published but has no chunks. A failure at any stage moves
the document to ``FAILED`` with the stage and message recorded; it is never
marked ``PUBLISHED``.

Embedding is the only network-bound step. It is retried with exponential
backoff for provider errors, but *not* for dimension mismatches: retrying a
768-vs-1024 contract violation would just fail three times.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.document import (
    Document,
    DocumentChunk,
    DocumentStatus,
    IngestionStatus,
)
from app.services.arabic import detect_language
from app.services.audit import record_event
from app.services.chunking import ChunkingConfig, chunk_pages, deduplicate
from app.services.embeddings import (
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingProviderError,
    EmbeddingResult,
    get_embedding_client,
)
from app.services.extraction import (
    ExtractedDocument,
    ExtractionError,
    UnsupportedFormatError,
    extract,
    validate_upload,
)

_EMBED_ATTEMPTS = 3
_EMBED_BACKOFF_SECONDS = 0.5


class EmbeddingProvider(Protocol):
    """The slice of the embedding client ingestion depends on."""

    model: str

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult: ...


class IngestionTransitionError(Exception):
    """An illegal move in the ingestion state machine."""


@dataclass
class IngestionOutcome:
    """Result of one ingestion attempt."""

    document: Document
    chunks: list[DocumentChunk] = field(default_factory=list)
    duplicate: bool = False
    error: str | None = None

    @property
    def published(self) -> bool:
        return self.document.ingestion_status == IngestionStatus.PUBLISHED.value

    @property
    def failed(self) -> bool:
        return self.document.ingestion_status == IngestionStatus.FAILED.value


_ALLOWED: dict[IngestionStatus, set[IngestionStatus]] = {
    IngestionStatus.RECEIVED: {IngestionStatus.VALIDATED},
    IngestionStatus.VALIDATED: {IngestionStatus.EXTRACTED},
    IngestionStatus.EXTRACTED: {IngestionStatus.NORMALIZED},
    IngestionStatus.NORMALIZED: {IngestionStatus.CHUNKED},
    IngestionStatus.CHUNKED: {IngestionStatus.EMBEDDED},
    IngestionStatus.EMBEDDED: {IngestionStatus.INDEXED},
    IngestionStatus.INDEXED: {IngestionStatus.PUBLISHED},
    IngestionStatus.PUBLISHED: set(),
    IngestionStatus.FAILED: {IngestionStatus.RECEIVED},
}


def transition(document: Document, target: IngestionStatus) -> None:
    """Move a document to ``target`` or raise if the move is illegal."""
    current = IngestionStatus(document.ingestion_status)
    if target is IngestionStatus.FAILED:
        if current is IngestionStatus.PUBLISHED:
            raise IngestionTransitionError("a published document cannot be failed")
        document.ingestion_status = target.value
        return
    if target not in _ALLOWED[current]:
        raise IngestionTransitionError(
            f"illegal ingestion transition {current.value} -> {target.value}"
        )
    document.ingestion_status = target.value


async def _embed_with_retry(embedder: EmbeddingProvider, texts: Sequence[str]) -> EmbeddingResult:
    last_error: Exception | None = None
    for attempt in range(_EMBED_ATTEMPTS):
        try:
            return await embedder.embed(texts)
        except EmbeddingDimensionError:
            raise
        except EmbeddingError as exc:
            last_error = exc
        except EmbeddingProviderError as exc:
            last_error = exc
        if attempt < _EMBED_ATTEMPTS - 1:
            await asyncio.sleep(_EMBED_BACKOFF_SECONDS * (2**attempt))
    assert last_error is not None
    raise last_error


async def _fail(
    session: AsyncSession,
    document: Document,
    stage: IngestionStatus,
    message: str,
    actor_id: uuid.UUID | None,
) -> IngestionOutcome:
    transition(document, IngestionStatus.FAILED)
    document.failure_stage = stage.value
    document.error_message = message[:2000]
    document.status = DocumentStatus.DRAFT.value
    await record_event(
        session,
        tenant_id=document.tenant_id,
        actor_id=actor_id,
        action="document.ingestion_failed",
        resource_type="document",
        resource_id=str(document.id),
        description=f"ingestion failed at {stage.value}",
        details={"stage": stage.value, "error": message[:500]},
        severity="error",
    )
    await session.commit()
    return IngestionOutcome(document=document, error=message)


def _chunk_source_location(page_number: int | None, start: int, end: int) -> str:
    if page_number is not None:
        return f"page {page_number}, chars {start}-{end}"
    return f"chars {start}-{end}"


async def _process(
    session: AsyncSession,
    document: Document,
    extracted: ExtractedDocument,
    *,
    actor_id: uuid.UUID | None,
    embedder: EmbeddingProvider,
    config: ChunkingConfig,
) -> IngestionOutcome:
    """Run every stage after validation for an already-persisted document."""
    # --- EXTRACTED ------------------------------------------------------
    document.content = extracted.text
    document.language = detect_language(extracted.text)
    document.page_count = extracted.page_count
    document.extracted_at = datetime.now(UTC)
    transition(document, IngestionStatus.EXTRACTED)
    await session.commit()

    # --- NORMALIZED -----------------------------------------------------
    # Normalisation is per chunk; this stage records that the raw text is now
    # safe to split and that the normaliser ran over every page.
    transition(document, IngestionStatus.NORMALIZED)
    await session.commit()

    # --- CHUNKED --------------------------------------------------------
    chunks = deduplicate(chunk_pages(extracted.pages, config))
    if not chunks:
        return await _fail(
            session, document, IngestionStatus.CHUNKED, "no chunks produced", actor_id
        )

    chunk_rows: list[DocumentChunk] = []
    for chunk in chunks:
        row = DocumentChunk(
            document_id=document.id,
            tenant_id=document.tenant_id,
            document_version=document.version,
            text=chunk.text,
            normalized_text=chunk.normalized,
            # Store a bounded digest: the raw similarity key can exceed the
            # column width for long Arabic sentences.
            similarity_key=hashlib.sha256(chunk.similarity_key.encode("utf-8")).hexdigest(),
            content_hash=hashlib.sha256(chunk.text.encode("utf-8")).hexdigest(),
            chunk_index=chunk.index,
            chunk_size=chunk.char_length,
            overlap_size=config.overlap_chars,
            start_char=chunk.start_char,
            end_char=chunk.end_char,
            page_number=chunk.page_number,
            source_location=_chunk_source_location(
                chunk.page_number, chunk.start_char, chunk.end_char
            ),
            is_embedded=False,
        )
        session.add(row)
        chunk_rows.append(row)
    transition(document, IngestionStatus.CHUNKED)
    await session.commit()

    # --- EMBEDDED -------------------------------------------------------
    try:
        result = await _embed_with_retry(embedder, [chunk.normalized for chunk in chunks])
    except EmbeddingError as exc:
        return await _fail(session, document, IngestionStatus.EMBEDDED, str(exc), actor_id)
    if len(result.vectors) != len(chunk_rows):
        return await _fail(
            session,
            document,
            IngestionStatus.EMBEDDED,
            f"provider returned {len(result.vectors)} vectors for {len(chunk_rows)} chunks",
            actor_id,
        )

    version = getattr(embedder, "model_version", None) or settings.EMBEDDING_MODEL
    now = datetime.now(UTC)
    for row, vector in zip(chunk_rows, result.vectors, strict=True):
        row.embedding = vector
        row.is_embedded = True
        row.embedding_model = result.model
        row.embedding_model_version = version
        row.embedding_dimensions = result.dimensions
        row.embedded_at = now
    transition(document, IngestionStatus.EMBEDDED)
    await session.commit()

    # --- INDEXED --------------------------------------------------------
    document.indexed_at = now
    transition(document, IngestionStatus.INDEXED)
    await session.commit()

    # --- PUBLISHED ------------------------------------------------------
    # The new version becomes effective at the instant it is published, and the
    # version it replaces stops being effective at the same instant. Half-open
    # intervals mean the two never overlap, so a current-policy query can only
    # see one of them.
    document.status = DocumentStatus.PUBLISHED.value
    document.published_at = now
    document.effective_from = now
    if document.previous_version_id is not None:
        previous = (
            await session.execute(
                select(Document).where(Document.id == document.previous_version_id)
            )
        ).scalar_one_or_none()
        if previous is not None and previous.superseded_by_id is None:
            previous.status = DocumentStatus.ARCHIVED.value
            previous.effective_to = now
            previous.superseded_by_id = document.id
    document.chunk_count = len(chunk_rows)
    transition(document, IngestionStatus.PUBLISHED)
    await record_event(
        session,
        tenant_id=document.tenant_id,
        actor_id=actor_id,
        action="document.ingested",
        resource_type="document",
        resource_id=str(document.id),
        description=f"published {len(chunk_rows)} chunks",
        details={
            "chunks": len(chunk_rows),
            "pages": document.page_count,
            "embedding_model": result.model,
            "embedding_dimensions": result.dimensions,
        },
    )
    await session.commit()
    return IngestionOutcome(document=document, chunks=chunk_rows)


async def ingest_document(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    created_by: uuid.UUID | None,
    filename: str | None,
    data: bytes,
    title: str | None = None,
    categories: list[str] | None = None,
    supersedes_id: uuid.UUID | None = None,
    embedder: EmbeddingProvider | None = None,
    config: ChunkingConfig | None = None,
) -> IngestionOutcome:
    """Validate and ingest an upload for one tenant.

    Raises :class:`UnsupportedFormatError` or ``FileTooLargeError`` before a
    document row exists; those map directly to 415/413. Failures after that
    point are recorded on the document and returned in the outcome.
    """
    upload = validate_upload(data, filename)
    embedder = embedder or get_embedding_client()
    config = config or ChunkingConfig()

    # Idempotency: identical bytes already published for this tenant.
    existing = (
        await session.execute(
            select(Document).where(
                Document.tenant_id == tenant_id,
                Document.content_hash == upload.content_hash,
                Document.ingestion_status == IngestionStatus.PUBLISHED.value,
            )
        )
    ).scalar_one_or_none()
    if existing is not None and supersedes_id is None:
        return IngestionOutcome(document=existing, duplicate=True)

    version = 1
    previous: Document | None = None
    if supersedes_id is not None:
        previous = (
            await session.execute(
                select(Document).where(
                    Document.id == supersedes_id, Document.tenant_id == tenant_id
                )
            )
        ).scalar_one_or_none()
        if previous is None:
            raise UnsupportedFormatError("document to supersede was not found")
        version = previous.version + 1

    document = Document(
        tenant_id=tenant_id,
        created_by=created_by,
        title=title or Path(upload.safe_name).stem or upload.safe_name,
        content="",  # filled after extraction
        language="unknown",
        source="uploaded",
        status=DocumentStatus.DRAFT.value,
        ingestion_status=IngestionStatus.RECEIVED.value,
        file_name=upload.safe_name,
        file_size=upload.size,
        file_type=upload.suffix.lstrip("."),
        mime_type=upload.mime_type,
        content_hash=upload.content_hash,
        storage_key=f"{tenant_id}/{uuid.uuid4().hex}{upload.suffix}",
        categories=categories or [],
        version=version,
        previous_version_id=previous.id if previous else None,
    )
    session.add(document)
    await session.flush()

    transition(document, IngestionStatus.VALIDATED)
    await session.commit()

    try:
        extracted = extract(data, upload)
    except ExtractionError as exc:
        return await _fail(session, document, IngestionStatus.EXTRACTED, str(exc), created_by)

    # The replaced version is archived when this one is published, not here: if
    # extraction or embedding fails, the old version must stay retrievable.

    return await _process(
        session,
        document,
        extracted,
        actor_id=created_by,
        embedder=embedder,
        config=config,
    )


async def reprocess_document(
    session: AsyncSession,
    document: Document,
    *,
    actor_id: uuid.UUID | None = None,
    embedder: EmbeddingProvider | None = None,
    config: ChunkingConfig | None = None,
) -> IngestionOutcome:
    """Re-run chunking and embedding from the stored raw text.

    Used after an embedding-model change or a transient provider failure. The
    raw ``content`` column is the source of truth, so no re-upload is needed.
    """
    if not (document.content or "").strip():
        return await _fail(
            session, document, IngestionStatus.RECEIVED, "document has no stored text", actor_id
        )

    document.ingestion_status = IngestionStatus.VALIDATED.value
    document.failure_stage = None
    document.error_message = None
    document.chunk_count = 0
    await session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
    await session.flush()

    extracted = ExtractedDocument(
        text=document.content,
        pages=[(1, document.content)],
        mime_type=document.mime_type or "text/plain",
    )
    return await _process(
        session,
        document,
        extracted,
        actor_id=actor_id,
        embedder=embedder or get_embedding_client(),
        config=config or ChunkingConfig(),
    )

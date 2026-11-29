"""Citation construction and validation.

Two directions matter:

* **from retrieval → citation**: a retrieved chunk already carries provenance,
  so a citation can be built without another query;
* **from a model proposal → citation**: the model may only cite ids it was
  given. This module resolves those ids against the database for the caller's
  tenant and rejects anything unknown. A rejected reference is never silently
  dropped from a "successful" answer; the caller must treat it as unsupported
  evidence and escalate or refuse.

An excerpt is bounded so a citation cannot smuggle an entire document into the
response, and it is taken from the stored text, not from the model's output.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentChunk, DocumentStatus
from app.services.retrieval import RetrievalResult, RetrievedChunk

MAX_EXCERPT_CHARS = 400

#: The only citation syntax the model is told to use.
CHUNK_ID_PATTERN = re.compile(
    r"\[([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]"
)


@dataclass(frozen=True)
class Citation:
    """A reference that has been checked against the database."""

    document_id: uuid.UUID
    document_title: str
    document_version: int
    chunk_id: uuid.UUID
    source_location: str | None
    page_number: int | None
    excerpt: str
    effective_from: datetime | None = None
    effective_to: datetime | None = None

    def as_dict(self) -> dict:
        return {
            "document_id": str(self.document_id),
            "document_title": self.document_title,
            "document_version": self.document_version,
            "chunk_id": str(self.chunk_id),
            "source_location": self.source_location,
            "page_number": self.page_number,
            "excerpt": self.excerpt,
            "effective_from": self.effective_from.isoformat() if self.effective_from else None,
            "effective_to": self.effective_to.isoformat() if self.effective_to else None,
        }


@dataclass(frozen=True)
class CitationRef:
    """An id pair proposed by a model, not yet trusted."""

    document_id: uuid.UUID
    chunk_id: uuid.UUID


@dataclass(frozen=True)
class CitationValidation:
    valid: list[Citation] = field(default_factory=list)
    rejected: list[CitationRef] = field(default_factory=list)

    @property
    def all_valid(self) -> bool:
        return not self.rejected


def _excerpt(text: str) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= MAX_EXCERPT_CHARS:
        return collapsed
    return collapsed[: MAX_EXCERPT_CHARS - 1].rstrip() + "…"


def extract_citation_ids(text: str) -> list[uuid.UUID]:
    """Return every bracketed chunk id in ``text``, in first-seen order."""
    seen: set[uuid.UUID] = set()
    ids: list[uuid.UUID] = []
    for match in CHUNK_ID_PATTERN.finditer(text):
        try:
            chunk_id = uuid.UUID(match.group(1))
        except ValueError:
            continue
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        ids.append(chunk_id)
    return ids


def extract_citation_refs(
    text: str,
    chunks: list[RetrievedChunk] | tuple[RetrievedChunk, ...],
) -> tuple[list[CitationRef], list[str]]:
    """Resolve bracketed ids against the evidence the model was given.

    This is the pure half of citation checking: no database, no tenant. It
    returns the refs that point at an accepted chunk and the ids that do not.
    A caller that needs provenance must still run :func:`validate_citations`
    against the database.
    """
    document_by_chunk = {chunk.chunk_id: chunk.document_id for chunk in chunks}
    refs: list[CitationRef] = []
    unknown: list[str] = []
    for chunk_id in extract_citation_ids(text):
        document_id = document_by_chunk.get(chunk_id)
        if document_id is None:
            unknown.append(str(chunk_id))
            continue
        refs.append(CitationRef(document_id=document_id, chunk_id=chunk_id))
    return refs, unknown


def validate_refs_against_evidence(
    refs: list[CitationRef],
    chunks: list[RetrievedChunk] | tuple[RetrievedChunk, ...],
) -> CitationValidation:
    """Validate refs without a database, using the accepted evidence only.

    This is the same provenance rule as :func:`validate_citations` (the chunk
    must exist in the evidence and belong to the stated document), evaluated
    against the chunks the model was actually shown. The evaluation harness and
    unit tests use it; production uses the database-backed function.
    """
    by_chunk = {chunk.chunk_id: chunk for chunk in chunks}
    valid: list[Citation] = []
    rejected: list[CitationRef] = []
    for ref in refs:
        chunk = by_chunk.get(ref.chunk_id)
        if chunk is None or chunk.document_id != ref.document_id:
            rejected.append(ref)
            continue
        valid.append(
            Citation(
                document_id=chunk.document_id,
                document_title=chunk.document_title,
                document_version=chunk.document_version,
                chunk_id=chunk.chunk_id,
                source_location=chunk.source_location,
                page_number=chunk.page_number,
                excerpt=_excerpt(chunk.text),
                effective_from=chunk.effective_from,
                effective_to=chunk.effective_to,
            )
        )
    return CitationValidation(valid=valid, rejected=rejected)


def citations_from_retrieval(result: RetrievalResult) -> list[Citation]:
    """Build citations from ranked chunks, one per chunk."""
    seen: set[uuid.UUID] = set()
    citations: list[Citation] = []
    for chunk in result.chunks:
        if chunk.chunk_id in seen:
            continue
        seen.add(chunk.chunk_id)
        citations.append(
            Citation(
                document_id=chunk.document_id,
                document_title=chunk.document_title,
                document_version=chunk.document_version,
                chunk_id=chunk.chunk_id,
                source_location=chunk.source_location,
                page_number=chunk.page_number,
                excerpt=_excerpt(chunk.text),
                effective_from=chunk.effective_from,
                effective_to=chunk.effective_to,
            )
        )
    return citations


async def validate_citations(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    refs: list[CitationRef],
) -> CitationValidation:
    """Resolve model-proposed refs against stored chunks for one tenant.

    A ref is valid only if the chunk exists, belongs to the stated document,
    and that document belongs to the tenant. The document need not still be
    ``published``: a citation to an archived version must keep resolving so old
    answers remain auditable.
    """
    if not refs:
        return CitationValidation()

    chunk_ids = [ref.chunk_id for ref in refs]
    rows = (
        await session.execute(
            select(DocumentChunk, Document)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.tenant_id == tenant_id,
                Document.tenant_id == tenant_id,
                DocumentChunk.id.in_(chunk_ids),
            )
        )
    ).all()
    by_chunk = {chunk.id: (chunk, document) for chunk, document in rows}

    valid: list[Citation] = []
    rejected: list[CitationRef] = []
    for ref in refs:
        pair = by_chunk.get(ref.chunk_id)
        if pair is None or pair[1].id != ref.document_id:
            rejected.append(ref)
            continue
        chunk, document = pair
        valid.append(
            Citation(
                document_id=document.id,
                document_title=document.title_ar or document.title,
                document_version=chunk.document_version,
                chunk_id=chunk.id,
                source_location=chunk.source_location,
                page_number=chunk.page_number,
                excerpt=_excerpt(chunk.text),
                effective_from=document.effective_from,
                effective_to=document.effective_to,
            )
        )
    return CitationValidation(valid=valid, rejected=rejected)


async def build_citations(
    session: AsyncSession, *, tenant_id: uuid.UUID, chunks: list[RetrievedChunk]
) -> list[Citation]:
    """Re-check retrieved chunks against the database before publishing them."""
    refs = [CitationRef(document_id=c.document_id, chunk_id=c.chunk_id) for c in chunks]
    validation = await validate_citations(session, tenant_id=tenant_id, refs=refs)
    return validation.valid


def is_published(status: str) -> bool:
    return status == DocumentStatus.PUBLISHED.value

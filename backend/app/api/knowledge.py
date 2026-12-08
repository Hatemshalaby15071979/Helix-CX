"""Knowledge base (documents) endpoints.

Documents, and the chunks derived from them, are only reachable through the
tenant of the authenticated caller. Chunk listing joins back to the document so
that a guessed chunk id cannot cross a tenant boundary.
"""

import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Principal, require
from app.core.permissions import Permission
from app.db import get_session
from app.db.tenant_context import commit_and_refresh
from app.models import Document, DocumentChunk
from app.schemas import (
    DocumentCreate,
    DocumentRead,
    DocumentUpdate,
    RetrievalRequest,
    RetrievalResponse,
)
from app.services.answerability import assess_answerability
from app.services.citations import citations_from_retrieval
from app.services.embeddings import get_embedding_client
from app.services.extraction import (
    MAX_UPLOAD_BYTES,
    FileTooLargeError,
    UnsupportedFormatError,
)
from app.services.ingestion import (
    EmbeddingProvider,
    IngestionOutcome,
    ingest_document,
    reprocess_document,
)
from app.services.retrieval import RetrievalFilters, retrieve

knowledge_router = APIRouter(prefix="/knowledge")


def get_embedder() -> EmbeddingProvider:
    """Dependency seam so tests can inject a deterministic embedder."""
    return get_embedding_client()


def _ingestion_error(outcome: IngestionOutcome) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "document_id": str(outcome.document.id),
            "stage": outcome.document.failure_stage,
            "error": outcome.error,
        },
    )


_NOT_FOUND = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")


async def _get_owned(
    session: AsyncSession, document_id: uuid.UUID, tenant_id: uuid.UUID
) -> Document:
    row = (
        await session.execute(
            select(Document).where(Document.id == document_id, Document.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise _NOT_FOUND
    return row


@knowledge_router.get("", response_model=list[DocumentRead])
async def list_documents(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    language: str | None = Query(None, max_length=10),
    principal: Principal = Depends(require(Permission.DOCUMENT_READ)),
    session: AsyncSession = Depends(get_session),
) -> list[Document]:
    """List the caller's documents with optional language filter."""
    query = select(Document).where(Document.tenant_id == principal.tenant_id)
    if language:
        query = query.where(Document.language == language)
    query = query.order_by(Document.created_at.desc()).offset(skip).limit(limit)
    return list((await session.execute(query)).scalars())


@knowledge_router.get("/search", response_model=list[DocumentRead])
async def search_documents(
    query: str = Query("", max_length=200, description="Keyword search text"),
    limit: int = Query(10, ge=1, le=50),
    principal: Principal = Depends(require(Permission.DOCUMENT_READ)),
    session: AsyncSession = Depends(get_session),
) -> list[Document]:
    """Keyword search across titles and bodies within the caller's tenant.

    Semantic retrieval over the vector column is a separate endpoint; this one
    exists so the UI has a working filter before embeddings are populated.
    """
    term = f"%{query}%"
    stmt = (
        select(Document)
        .where(
            Document.tenant_id == principal.tenant_id,
            or_(
                Document.title.ilike(term),
                Document.title_ar.ilike(term),
                Document.content.ilike(term),
                Document.content_ar.ilike(term),
            ),
        )
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars())


@knowledge_router.post("/retrieve", response_model=RetrievalResponse)
async def retrieve_chunks(
    payload: RetrievalRequest,
    principal: Principal = Depends(require(Permission.DOCUMENT_READ)),
    session: AsyncSession = Depends(get_session),
    embedder: EmbeddingProvider = Depends(get_embedder),
) -> RetrievalResponse:
    """Hybrid semantic + lexical retrieval, tenant-scoped in SQL.

    Returns ranked chunks, database-validated citations, and an explicit
    evidence decision so the caller knows whether to answer or escalate.
    """
    filters = RetrievalFilters(
        document_ids=tuple(payload.document_ids),
        language=payload.language,
        as_of=payload.as_of,
    )
    result = await retrieve(
        session,
        tenant_id=principal.tenant_id,
        query=payload.query,
        embedder=embedder,
        top_k=payload.limit,
        filters=filters,
    )
    citations = citations_from_retrieval(result)
    decision = assess_answerability(result, now=payload.as_of, historical=payload.as_of is not None)
    return RetrievalResponse(
        query=result.query,
        normalized_query=result.normalized_query,
        chunks=[chunk.as_dict() for chunk in result.chunks],
        citations=[citation.as_dict() for citation in citations],
        sufficient_evidence=decision.sufficient,
        evidence_reason=decision.reason,
        evidence_outcome=decision.outcome.value,
        evidence_signals=decision.signals.as_dict(),
        candidates=result.candidates,
    )


@knowledge_router.get("/{document_id}", response_model=DocumentRead)
async def get_document(
    document_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.DOCUMENT_READ)),
    session: AsyncSession = Depends(get_session),
) -> Document:
    """Get one document owned by the caller's tenant."""
    return await _get_owned(session, document_id, principal.tenant_id)


@knowledge_router.get("/{document_id}/chunks", response_model=list[dict])
async def get_document_chunks(
    document_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.DOCUMENT_READ)),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    """List the chunks of a document the caller is allowed to read."""
    document = await _get_owned(session, document_id, principal.tenant_id)
    rows = (
        await session.execute(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document.id)
            .order_by(DocumentChunk.chunk_index)
        )
    ).scalars()
    return [
        {
            "id": str(chunk.id),
            "document_id": str(chunk.document_id),
            "chunk_index": chunk.chunk_index,
            "text": chunk.text,
            "is_embedded": chunk.is_embedded,
            "embedding_model": chunk.embedding_model,
        }
        for chunk in rows
    ]


@knowledge_router.post("", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
async def create_document(
    payload: DocumentCreate,
    principal: Principal = Depends(require(Permission.DOCUMENT_WRITE)),
    session: AsyncSession = Depends(get_session),
    embedder: EmbeddingProvider = Depends(get_embedder),
) -> Document:
    """Create a document through the same ingestion pipeline as an upload.

    A JSON-created document is chunked and embedded exactly like a file, so it
    is retrievable immediately. Bypassing ingestion here would create rows that
    look published but have no chunks.
    """
    try:
        outcome = await ingest_document(
            session,
            tenant_id=principal.tenant_id,
            created_by=principal.user_id,
            filename=f"{payload.title[:80]}.txt",
            data=payload.content.encode("utf-8"),
            title=payload.title,
            categories=payload.categories,
            embedder=embedder,
        )
    except UnsupportedFormatError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
        ) from exc

    if outcome.failed:
        raise _ingestion_error(outcome)

    document = outcome.document
    for name in (
        "title_ar",
        "content_ar",
        "content_en",
        "type",
        "source",
        "url",
        "tags",
        "custom_metadata",
    ):
        value = getattr(payload, name)
        if value not in (None, [], {}):
            setattr(document, name, value)
    await commit_and_refresh(session, document, document.tenant_id)
    return document


@knowledge_router.post("/upload", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    title: str | None = Query(None, max_length=500),
    category: str | None = Query(None, max_length=100),
    supersedes_id: uuid.UUID | None = Query(
        None, description="Publish this upload as the next version of that document"
    ),
    principal: Principal = Depends(require(Permission.DOCUMENT_WRITE)),
    session: AsyncSession = Depends(get_session),
    embedder: EmbeddingProvider = Depends(get_embedder),
) -> Document:
    """Accept TXT, MD, CSV, JSON, PDF or DOCX and run full ingestion.

    The response carries ``ingestion_status``. A file that fails extraction or
    embedding is stored with status ``failed`` and returned as a 422 with the
    stage and message, never as a published document.
    """
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        outcome = await ingest_document(
            session,
            tenant_id=principal.tenant_id,
            created_by=principal.user_id,
            filename=file.filename,
            data=raw,
            title=title,
            categories=[category] if category else None,
            supersedes_id=supersedes_id,
            embedder=embedder,
        )
    except FileTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    except UnsupportedFormatError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
        ) from exc

    if outcome.failed:
        raise _ingestion_error(outcome)
    return outcome.document


@knowledge_router.post("/{document_id}/reprocess", response_model=DocumentRead)
async def reprocess(
    document_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.DOCUMENT_WRITE)),
    session: AsyncSession = Depends(get_session),
    embedder: EmbeddingProvider = Depends(get_embedder),
) -> Document:
    """Re-chunk and re-embed from the stored raw text."""
    document = await _get_owned(session, document_id, principal.tenant_id)
    outcome = await reprocess_document(
        session,
        document,
        actor_id=principal.user_id,
        embedder=embedder,
    )
    if outcome.failed:
        raise _ingestion_error(outcome)
    await session.refresh(document)
    return document


@knowledge_router.patch("/{document_id}", response_model=DocumentRead)
async def update_document(
    document_id: uuid.UUID,
    payload: DocumentUpdate,
    principal: Principal = Depends(require(Permission.DOCUMENT_WRITE)),
    session: AsyncSession = Depends(get_session),
) -> Document:
    """Apply a partial update to a document in the caller's tenant."""
    document = await _get_owned(session, document_id, principal.tenant_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(document, field, value)
    await commit_and_refresh(session, document, document.tenant_id)
    return document


@knowledge_router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.DOCUMENT_DELETE)),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Delete a document and its chunks."""
    document = await _get_owned(session, document_id, principal.tenant_id)
    chunks = (
        await session.execute(select(DocumentChunk).where(DocumentChunk.document_id == document.id))
    ).scalars()
    for chunk in chunks:
        await session.delete(chunk)
    await session.delete(document)
    await session.commit()

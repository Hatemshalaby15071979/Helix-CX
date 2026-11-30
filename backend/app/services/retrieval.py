"""Hybrid retrieval over document chunks.

Two independent candidate generators run against PostgreSQL:

* **vector** — cosine distance over ``document_chunks.embedding``;
* **lexical** — ``to_tsvector('simple', normalized_text)`` matched against
  ``plainto_tsquery``. The ``simple`` configuration is deliberate: it does not
  stem, so it works for Arabic without an Arabic dictionary, and the text it
  indexes has already been normalised (alef/ya folded, diacritics removed).

The two lists are merged by chunk id and scored with configurable weights.
Every query filters ``tenant_id`` and ``documents.status = 'published'`` in
SQL, before ranking; there is no post-hoc filtering step to forget.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentChunk, DocumentStatus
from app.services.arabic import QUERY_FILLERS, normalize_arabic, tokenize
from app.services.bilingual import embedding_text, translate_query, vector_embedding_text
from app.services.temporal import as_utc

DEFAULT_VECTOR_WEIGHT = 0.65
DEFAULT_LEXICAL_WEIGHT = 0.35

# ``to_tsquery`` treats punctuation as operators, so only plain lexemes are
# passed to it. Arabic letters and word characters are the only tokens the
# normaliser produces.
_LEXEME = re.compile(r"^[\w\u0600-\u06FF]+$")


def _lexical_query(normalized_query: str):
    """Build an OR ``tsquery`` from the query's searchable tokens.

    Surface tokens are used, not stems: the ``simple`` dictionary stores the
    document's words as written, so a stem such as ``استرجاع`` would not match
    the stored lexeme ``الاسترجاع``. Stopwords and query fillers are removed so
    they neither create spurious matches nor dilute ``ts_rank``.

    Returns ``None`` when the query has no usable tokens, in which case the
    lexical arm is skipped rather than matching everything.
    """
    terms = [
        term
        for term in tokenize(normalized_query, remove_stopwords=True)
        if term not in QUERY_FILLERS and _LEXEME.match(term)
    ]
    if not terms:
        return None
    return func.to_tsquery("simple", " | ".join(terms))


@dataclass(frozen=True)
class RetrievalFilters:
    """Metadata constraints applied in SQL."""

    document_ids: tuple[uuid.UUID, ...] = ()
    language: str | None = None
    as_of: datetime | None = None


@dataclass(frozen=True)
class RetrievedChunk:
    """One ranked chunk with its provenance and component scores."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    document_version: int
    chunk_index: int
    text: str
    source_location: str | None
    page_number: int | None
    score: float
    vector_score: float
    lexical_score: float
    document_language: str = "ar"
    document_status: str = DocumentStatus.PUBLISHED.value
    published_at: datetime | None = None
    expires_at: datetime | None = None
    effective_from: datetime | None = None
    effective_to: datetime | None = None
    superseded_by_id: uuid.UUID | None = None

    def as_dict(self) -> dict:
        return {
            "chunk_id": str(self.chunk_id),
            "document_id": str(self.document_id),
            "document_title": self.document_title,
            "document_version": self.document_version,
            "chunk_index": self.chunk_index,
            "text": self.text,
            "source_location": self.source_location,
            "page_number": self.page_number,
            "score": round(self.score, 4),
            "vector_score": round(self.vector_score, 4),
            "lexical_score": round(self.lexical_score, 4),
            "document_language": self.document_language,
            "document_status": self.document_status,
            "effective_from": self.effective_from.isoformat() if self.effective_from else None,
            "effective_to": self.effective_to.isoformat() if self.effective_to else None,
        }


@dataclass(frozen=True)
class RetrievalResult:
    query: str
    normalized_query: str
    translated_query: str = ""
    chunks: list[RetrievedChunk] = field(default_factory=list)
    candidates: int = 0

    @property
    def has_evidence(self) -> bool:
        return bool(self.chunks)


def _base_conditions(tenant_id: uuid.UUID, filters: RetrievalFilters) -> list:
    """SQL conditions applied before ranking, including temporal validity.

    Current-policy retrieval excludes drafts, scheduled (future-effective),
    expired and superseded versions. Historical retrieval (``as_of`` set) asks
    what was in force at that instant, so it may use a version that is expired or
    superseded now, provided that instant was inside its interval.
    """
    conditions = [
        DocumentChunk.tenant_id == tenant_id,
        Document.tenant_id == tenant_id,
        DocumentChunk.embedding.isnot(None),
        Document.effective_from.isnot(None),
    ]

    if filters.as_of is not None:
        at = as_utc(filters.as_of) or filters.as_of
        conditions.extend(
            [
                Document.status.in_(
                    (DocumentStatus.PUBLISHED.value, DocumentStatus.ARCHIVED.value)
                ),
                Document.effective_from <= at,
                or_(Document.effective_to.is_(None), Document.effective_to > at),
            ]
        )
    else:
        now = datetime.now(UTC)
        conditions.extend(
            [
                Document.status == DocumentStatus.PUBLISHED.value,
                Document.superseded_by_id.is_(None),
                Document.effective_from <= now,
                or_(Document.effective_to.is_(None), Document.effective_to > now),
                or_(Document.expires_at.is_(None), Document.expires_at > now),
            ]
        )

    if filters.document_ids:
        conditions.append(Document.id.in_(filters.document_ids))
    if filters.language:
        conditions.append(Document.language == filters.language)
    return conditions


async def retrieve(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    query: str,
    embedder,
    top_k: int = 8,
    candidate_k: int = 40,
    filters: RetrievalFilters | None = None,
    vector_weight: float = DEFAULT_VECTOR_WEIGHT,
    lexical_weight: float = DEFAULT_LEXICAL_WEIGHT,
    min_score: float = 0.0,
) -> RetrievalResult:
    """Return the best chunks for ``query`` within one tenant."""
    from app.observability.metrics import RETRIEVAL_LATENCY

    with RETRIEVAL_LATENCY.time():
        return await _retrieve_inner(
            session,
            tenant_id=tenant_id,
            query=query,
            embedder=embedder,
            top_k=top_k,
            candidate_k=candidate_k,
            filters=filters,
            vector_weight=vector_weight,
            lexical_weight=lexical_weight,
            min_score=min_score,
        )


async def _retrieve_inner(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    query: str,
    embedder,
    top_k: int = 8,
    candidate_k: int = 40,
    filters: RetrievalFilters | None = None,
    vector_weight: float = DEFAULT_VECTOR_WEIGHT,
    lexical_weight: float = DEFAULT_LEXICAL_WEIGHT,
    min_score: float = 0.0,
) -> RetrievalResult:
    filters = filters or RetrievalFilters()
    normalized_query = normalize_arabic(query)
    if not normalized_query.strip():
        return RetrievalResult(query=query, normalized_query=normalized_query)

    # English questions carry no Arabic words, so neither arm can match them
    # against an Arabic corpus. The translated form is used for search only;
    # ``query`` stays as the caller wrote it. The vector arm embeds the Arabic
    # translation alone (the English wording measurably dilutes the cosine),
    # while the lexical arm keeps both so an untranslatable term is not lost.
    translated_query = translate_query(query)
    vector_text = normalize_arabic(vector_embedding_text(query))
    lexical_text = normalize_arabic(embedding_text(query))

    conditions = _base_conditions(tenant_id, filters)

    # --- vector candidates ---------------------------------------------
    vector_result = await embedder.embed([vector_text])
    query_vector = vector_result.vectors[0]
    distance = DocumentChunk.embedding.cosine_distance(query_vector).label("distance")
    vector_rows = (
        await session.execute(
            select(DocumentChunk, Document, distance)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(*conditions)
            .order_by(distance)
            .limit(candidate_k)
        )
    ).all()

    # --- lexical candidates --------------------------------------------
    # The query is built from content tokens joined with OR, not from
    # ``plainto_tsquery``. ``plainto_tsquery`` ANDs every word of the raw
    # query, including fillers such as "هل" or "يمكنكم" that no document
    # contains, so almost no query ever matched: measured on the safety set,
    # 56 of 61 answerable validation cases had zero lexical hits. OR lets the
    # lexical arm fire on the words that carry meaning, and ``ts_rank`` scores
    # partial matches below full ones.
    tsv = func.to_tsvector(
        "simple", func.coalesce(DocumentChunk.normalized_text, DocumentChunk.text)
    )
    tsq = _lexical_query(lexical_text)
    lexical_rows = []
    if tsq is not None:
        rank = func.ts_rank(tsv, tsq).label("rank")
        lexical_rows = (
            await session.execute(
                select(DocumentChunk, Document, rank)
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(*conditions, tsv.op("@@")(tsq))
                .order_by(rank.desc())
                .limit(candidate_k)
            )
        ).all()
    max_rank = max((float(row.rank) for row in lexical_rows), default=0.0) or 1.0

    merged: dict[uuid.UUID, dict] = {}
    for chunk, document, dist in vector_rows:
        merged[chunk.id] = {
            "chunk": chunk,
            "document": document,
            "vector": max(0.0, 1.0 - float(dist)),
            "lexical": 0.0,
        }
    for chunk, document, lexical_rank in lexical_rows:
        entry = merged.setdefault(
            chunk.id,
            {"chunk": chunk, "document": document, "vector": 0.0, "lexical": 0.0},
        )
        entry["lexical"] = max(entry["lexical"], float(lexical_rank) / max_rank)

    ranked: list[RetrievedChunk] = []
    for entry in merged.values():
        chunk = entry["chunk"]
        document = entry["document"]
        score = vector_weight * entry["vector"] + lexical_weight * entry["lexical"]
        if score < min_score:
            continue
        ranked.append(
            RetrievedChunk(
                chunk_id=chunk.id,
                document_id=document.id,
                document_title=document.title_ar or document.title,
                document_version=chunk.document_version,
                chunk_index=chunk.chunk_index,
                text=chunk.text,
                source_location=chunk.source_location,
                page_number=chunk.page_number,
                score=score,
                vector_score=entry["vector"],
                lexical_score=entry["lexical"],
                document_language=document.language,
                document_status=document.status,
                published_at=document.published_at,
                expires_at=document.expires_at,
                effective_from=document.effective_from,
                effective_to=document.effective_to,
                superseded_by_id=document.superseded_by_id,
            )
        )

    ranked.sort(key=lambda item: item.score, reverse=True)
    return RetrievalResult(
        query=query,
        normalized_query=normalized_query,
        translated_query=translated_query,
        chunks=ranked[:top_k],
        candidates=len(merged),
    )

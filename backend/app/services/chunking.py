"""Sentence-aware, page-aware chunking for the knowledge base.

Why not a fixed character window? A window that cuts mid-sentence produces a
chunk whose embedding is dominated by a fragment, and a citation that points
at half a clause. This module therefore:

* splits on sentence boundaries (Latin and Arabic terminators) and on
  paragraph breaks;
* accumulates whole sentences until the configured character budget is reached;
* overlaps the tail sentences of one chunk into the next so a fact that spans
  a boundary is retrievable from both sides;
* falls back to a hard character window only for a single sentence longer than
  the budget, and marks that chunk so the caller can see it happened;
* keeps absolute character offsets so every chunk traces back to the source.

Page references are preserved by :func:`chunk_pages`, which chunks each page
independently and stamps the page number on the resulting chunks.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from app.services.arabic import detect_language, normalize_arabic, similarity_key

# Sentence terminators: Latin . ! ?, Arabic question mark, Arabic semicolon,
# and newline (line-per-item documents such as FAQs).
_TERMINATORS = frozenset(".!?؟؛\n")
_HAS_CONTENT = re.compile(r"\w", re.UNICODE)


@dataclass(frozen=True)
class ChunkingConfig:
    """Character budget and overlap. Tuned for nomic-embed-text's context."""

    target_chars: int = 900
    overlap_chars: int = 150
    min_chars: int = 10
    strip_whitespace: bool = True

    def __post_init__(self) -> None:
        if self.target_chars <= 0:
            raise ValueError("target_chars must be positive")
        if self.overlap_chars < 0:
            raise ValueError("overlap_chars must not be negative")
        if self.overlap_chars >= self.target_chars:
            raise ValueError("overlap_chars must be smaller than target_chars")


@dataclass(frozen=True)
class Chunk:
    """One retrievable unit plus everything needed to cite it.

    ``text`` is the immutable original slice. ``normalized`` is the search form
    and is what gets embedded. ``similarity_key`` is used for duplicate
    detection. The provenance fields are filled by :meth:`with_provenance`
    before the chunk is persisted, so the chunker itself stays storage-agnostic.
    """

    index: int
    text: str
    normalized: str
    similarity_key: str
    start_char: int
    end_char: int
    language: str
    page_number: int | None = None
    token_estimate: int = 0
    hard_split: bool = False
    tenant_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    document_version: int | None = None
    embedding_model: str | None = None
    embedding_dimensions: int | None = None

    @property
    def char_length(self) -> int:
        return len(self.text)

    def with_provenance(
        self,
        *,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
        document_version: int,
        embedding_model: str | None = None,
        embedding_dimensions: int | None = None,
    ) -> Chunk:
        """Return a copy bound to a tenant, document and version."""
        return replace(
            self,
            tenant_id=tenant_id,
            document_id=document_id,
            document_version=document_version,
            embedding_model=embedding_model,
            embedding_dimensions=embedding_dimensions,
        )


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    """Return ``(start, end)`` offsets of sentence-like units.

    A unit ends at a terminator, inclusive. Whitespace-only or
    punctuation-only units are merged into the previous unit so that ``...``
    does not produce three empty chunks.
    """
    spans: list[tuple[int, int]] = []
    start: int | None = None
    for index, char in enumerate(text):
        if start is None:
            if char.isspace():
                continue
            start = index
        if char in _TERMINATORS:
            spans.append((start, index + 1))
            start = None
    if start is not None:
        end = len(text)
        while end > start and text[end - 1].isspace():
            end -= 1
        if end > start:
            spans.append((start, end))

    merged: list[tuple[int, int]] = []
    for span_start, span_end in spans:
        if not _HAS_CONTENT.search(text[span_start:span_end]):
            if merged:
                merged[-1] = (merged[-1][0], span_end)
            continue
        merged.append((span_start, span_end))
    return merged


def _hard_split(text: str, start: int, end: int, config: ChunkingConfig) -> list[tuple[int, int]]:
    """Split a single over-long unit into overlapping fixed windows."""
    windows: list[tuple[int, int]] = []
    cursor = start
    step = max(1, config.target_chars - config.overlap_chars)
    while cursor < end:
        window_end = min(cursor + config.target_chars, end)
        windows.append((cursor, window_end))
        if window_end >= end:
            break
        cursor += step
    return windows


def _make_chunk(
    text: str, start: int, end: int, index: int, page_number: int | None, hard: bool
) -> Chunk:
    raw = text[start:end]
    return Chunk(
        index=index,
        text=raw,
        normalized=normalize_arabic(raw),
        similarity_key=similarity_key(raw),
        start_char=start,
        end_char=end,
        language=detect_language(raw),
        page_number=page_number,
        token_estimate=max(1, len(raw) // 4),
        hard_split=hard,
    )


def chunk_text(
    text: str,
    config: ChunkingConfig | None = None,
    *,
    page_number: int | None = None,
    start_index: int = 0,
) -> list[Chunk]:
    """Chunk ``text`` into sentence-aligned, overlapping units.

    Returns chunks with absolute offsets into ``text``. Empty or
    whitespace-only input yields ``[]``.
    """
    config = config or ChunkingConfig()
    if not isinstance(text, str):
        raise TypeError(f"expected str, got {type(text).__name__}")
    if not text.strip():
        return []

    spans = _sentence_spans(text)
    if not spans:
        return []

    chunks: list[Chunk] = []
    index = start_index
    i = 0
    total = len(spans)

    while i < total:
        # Grow the chunk by whole sentences while it fits the budget.
        j = i
        while j < total and (spans[j][1] - spans[i][0]) <= config.target_chars:
            j += 1

        if j == i:
            # A single sentence exceeds the budget: hard-split it.
            unit_start, unit_end = spans[i]
            for window_start, window_end in _hard_split(text, unit_start, unit_end, config):
                chunk = _make_chunk(text, window_start, window_end, index, page_number, hard=True)
                if len(chunk.text.strip()) >= config.min_chars:
                    chunks.append(chunk)
                    index += 1
            i += 1
            continue

        start = spans[i][0]
        end = spans[j - 1][1]
        chunk = _make_chunk(text, start, end, index, page_number, hard=False)
        if len(chunk.text.strip()) >= config.min_chars:
            chunks.append(chunk)
            index += 1

        if j >= total:
            break

        # Overlap: start the next chunk far enough back that the tail of this
        # chunk (at most overlap_chars) is repeated. Never move backwards.
        k = j
        while k - 1 > i and (spans[j - 1][1] - spans[k - 1][0]) <= config.overlap_chars:
            k -= 1
        i = max(k, i + 1)

    # Never lose a document that consists only of sub-minimum fragments: if the
    # floor removed everything, emit the whole content as one chunk.
    if not chunks and spans:
        chunks.append(_make_chunk(text, spans[0][0], spans[-1][1], index, page_number, hard=False))

    return chunks


def chunk_pages(
    pages: Sequence[tuple[int, str]],
    config: ChunkingConfig | None = None,
) -> list[Chunk]:
    """Chunk a paginated document, preserving each chunk's page number.

    ``pages`` is an ordered sequence of ``(page_number, text)``. Chunks never
    span two pages, which keeps page citations exact.
    """
    config = config or ChunkingConfig()
    chunks: list[Chunk] = []
    for page_number, page_text in pages:
        page_chunks = chunk_text(
            page_text,
            config,
            page_number=page_number,
            start_index=len(chunks),
        )
        chunks.extend(page_chunks)
    return chunks


def deduplicate(chunks: Iterable[Chunk], existing_keys: Iterable[str] = ()) -> list[Chunk]:
    """Drop chunks whose normalised content already appeared.

    Duplicates are common in scraped knowledge bases (repeated headers, copied
    procedures). Embedding them twice wastes vectors and makes retrieval return
    the same evidence under two ids.
    """
    seen = set(existing_keys)
    unique: list[Chunk] = []
    for chunk in chunks:
        if chunk.similarity_key in seen:
            continue
        seen.add(chunk.similarity_key)
        unique.append(chunk)
    return unique

"""Tests for the sentence-aware chunker."""

from __future__ import annotations

import uuid

import pytest

from app.services.chunking import (
    Chunk,
    ChunkingConfig,
    chunk_pages,
    chunk_text,
    deduplicate,
)


def _arabic_sentences(count: int) -> str:
    return " ".join(f"هذه جملة رقم {i} تشرح سياسة الاسترجاع بالتفصيل." for i in range(count))


class TestConfigValidation:
    def test_rejects_non_positive_target(self) -> None:
        with pytest.raises(ValueError):
            ChunkingConfig(target_chars=0)

    def test_rejects_overlap_ge_target(self) -> None:
        with pytest.raises(ValueError):
            ChunkingConfig(target_chars=100, overlap_chars=100)

    def test_rejects_negative_overlap(self) -> None:
        with pytest.raises(ValueError):
            ChunkingConfig(overlap_chars=-1)


class TestChunkText:
    def test_empty_input(self) -> None:
        assert chunk_text("") == []
        assert chunk_text("   \n\t ") == []

    def test_non_string_rejected(self) -> None:
        with pytest.raises(TypeError):
            chunk_text(123)  # type: ignore[arg-type]

    def test_single_short_sentence(self) -> None:
        chunks = chunk_text("مرحبا بالعالم.")
        assert len(chunks) == 1
        assert chunks[0].index == 0
        assert chunks[0].text == "مرحبا بالعالم."

    def test_offsets_trace_back_to_source(self) -> None:
        text = _arabic_sentences(12)
        for chunk in chunk_text(text, ChunkingConfig(target_chars=200, overlap_chars=40)):
            assert text[chunk.start_char : chunk.end_char] == chunk.text

    def test_multiple_chunks_when_over_budget(self) -> None:
        text = _arabic_sentences(12)
        chunks = chunk_text(text, ChunkingConfig(target_chars=200, overlap_chars=40))
        assert len(chunks) > 1
        assert [c.index for c in chunks] == list(range(len(chunks)))

    def test_overlap_repeats_tail(self) -> None:
        text = _arabic_sentences(10)
        chunks = chunk_text(text, ChunkingConfig(target_chars=220, overlap_chars=80))
        assert len(chunks) >= 2
        # The second chunk starts before the first ends: that is the overlap.
        assert chunks[1].start_char < chunks[0].end_char

    def test_no_overlap_when_disabled(self) -> None:
        text = _arabic_sentences(10)
        chunks = chunk_text(text, ChunkingConfig(target_chars=220, overlap_chars=0))
        for previous, current in zip(chunks, chunks[1:], strict=False):
            assert current.start_char >= previous.end_char

    def test_hard_split_for_overlong_sentence(self) -> None:
        text = "ا" * 500 + "."
        chunks = chunk_text(text, ChunkingConfig(target_chars=100, overlap_chars=20))
        assert len(chunks) > 1
        assert all(c.hard_split for c in chunks)
        assert all(c.char_length <= 100 for c in chunks)

    def test_arabic_question_mark_terminates(self) -> None:
        chunks = chunk_text(
            "ما هي سياسة الاسترجاع؟ هل يمكنني الإلغاء؟",
            ChunkingConfig(target_chars=30, overlap_chars=0),
        )
        assert len(chunks) == 2

    def test_newline_terminates_line_items(self) -> None:
        text = "البند الأول: الاسترجاع خلال 14 يوم.\nالبند الثاني: الإلغاء مجاني."
        chunks = chunk_text(text, ChunkingConfig(target_chars=60, overlap_chars=0))
        assert len(chunks) == 2

    def test_normalized_and_language_set(self) -> None:
        chunks = chunk_text("يُرجى إرسال نسخة من الهوية.")
        # Default normalisation keeps ta marbuta; diacritics and alef variants fold.
        assert chunks[0].normalized == "يرجي ارسال نسخة من الهوية."
        assert chunks[0].language == "ar"

    def test_min_chars_drops_tiny_fragment(self) -> None:
        text = "أ.\nهذه جملة كاملة وواضحة المعنى."
        chunks = chunk_text(text, ChunkingConfig(target_chars=20, overlap_chars=0, min_chars=15))
        assert all(len(c.text.strip()) >= 15 for c in chunks)
        assert len(chunks) == 1


class TestChunkPages:
    def test_page_numbers_preserved(self) -> None:
        pages = [(1, "صفحة أولى تحتوي على نص."), (2, "صفحة ثانية تحتوي على نص آخر.")]
        chunks = chunk_pages(pages)
        assert {c.page_number for c in chunks} == {1, 2}

    def test_indexes_are_sequential_across_pages(self) -> None:
        pages = [(1, _arabic_sentences(4)), (2, _arabic_sentences(4))]
        chunks = chunk_pages(pages, ChunkingConfig(target_chars=150, overlap_chars=30))
        assert [c.index for c in chunks] == list(range(len(chunks)))

    def test_chunks_never_cross_pages(self) -> None:
        pages = [(1, "نص الصفحة الأولى."), (2, "نص الصفحة الثانية.")]
        for chunk in chunk_pages(pages):
            source = dict(pages)[chunk.page_number]
            assert chunk.text in source


class TestDeduplicate:
    def _chunk(self, text: str, index: int) -> Chunk:
        return (
            chunk_text(text)[0]
            if index == 0
            else Chunk(
                index=index,
                text=text,
                normalized=text,
                similarity_key="same",
                start_char=0,
                end_char=len(text),
                language="ar",
            )
        )

    def test_removes_duplicate_content(self) -> None:
        chunks = chunk_text("سياسة الاسترجاع. سياسة الاسترجاع.")
        unique = deduplicate(chunks)
        assert len(unique) == 1

    def test_respects_existing_keys(self) -> None:
        chunks = chunk_text("سياسة الاسترجاع.")
        unique = deduplicate(chunks, existing_keys=[chunks[0].similarity_key])
        assert unique == []

    def test_keeps_distinct(self) -> None:
        chunks = chunk_text(
            "سياسة الاسترجاع. سياسة الإلغاء.",
            ChunkingConfig(target_chars=20, overlap_chars=0),
        )
        assert len(chunks) == 2
        assert len(deduplicate(chunks)) == 2


class TestProvenance:
    def test_with_provenance_returns_bound_copy(self) -> None:
        tenant = uuid.uuid4()
        document = uuid.uuid4()
        chunk = chunk_text("نص كافٍ للتقطيع.")[0]
        bound = chunk.with_provenance(
            tenant_id=tenant,
            document_id=document,
            document_version=3,
            embedding_model="nomic-embed-text:latest",
            embedding_dimensions=768,
        )
        assert bound.tenant_id == tenant
        assert bound.document_id == document
        assert bound.document_version == 3
        assert bound.embedding_dimensions == 768
        # Original remains unbound (frozen dataclass, copy semantics).
        assert chunk.tenant_id is None

"""Contract tests for the embedding client.

These tests assert the invariants the audit found missing: no truncation, no
padding, no silent acceptance of a provider whose dimensionality disagrees with
the schema, and explicit recording of any normalisation the client performs.
"""

from __future__ import annotations

import math
import socket

import pytest

from app.core.config import settings
from app.models import Customer, Document, DocumentChunk
from app.services.embeddings import (
    EmbeddingDimensionError,
    EmbeddingInputError,
    OllamaEmbeddingClient,
    ProviderContract,
)


def _client(dimensions: int = 768) -> OllamaEmbeddingClient:
    return OllamaEmbeddingClient(dimensions=dimensions, tolerance=1e-3)


def _unit_vector(dimensions: int, scale: float = 1.0) -> list[float]:
    base = [1.0] * dimensions
    norm = math.sqrt(sum(v * v for v in base))
    return [v / norm * scale for v in base]


class TestSchemaContract:
    def test_settings_match_every_vector_column(self):
        assert settings.EMBEDDING_DIMENSIONS == 768
        for column in (
            Customer.__table__.c.embedding,
            Document.__table__.c.embedding,
            DocumentChunk.__table__.c.embedding,
        ):
            assert column.type.dim == settings.EMBEDDING_DIMENSIONS, column

    def test_no_column_still_declares_1024(self):
        dims = {
            Customer.__table__.c.embedding.type.dim,
            Document.__table__.c.embedding.type.dim,
            DocumentChunk.__table__.c.embedding.type.dim,
        }
        assert 1024 not in dims


class TestVectorValidation:
    def test_correct_length_accepted(self):
        vector, normalised = _client()._validate_vector(_unit_vector(768))
        assert len(vector) == 768
        assert normalised is False

    def test_short_vector_rejected_not_padded(self):
        with pytest.raises(EmbeddingDimensionError) as exc:
            _client()._validate_vector(_unit_vector(512))
        assert "768" in str(exc.value)
        assert "truncate or pad" in str(exc.value)

    def test_long_vector_rejected_not_truncated(self):
        with pytest.raises(EmbeddingDimensionError):
            _client()._validate_vector(_unit_vector(1024))

    def test_nan_rejected(self):
        vector = _unit_vector(768)
        vector[10] = float("nan")
        with pytest.raises(EmbeddingDimensionError, match="NaN"):
            _client()._validate_vector(vector)

    def test_infinity_rejected(self):
        vector = _unit_vector(768)
        vector[0] = float("inf")
        with pytest.raises(EmbeddingDimensionError, match="NaN"):
            _client()._validate_vector(vector)

    def test_zero_vector_rejected(self):
        with pytest.raises(EmbeddingDimensionError, match="zero magnitude"):
            _client()._validate_vector([0.0] * 768)

    def test_non_numeric_rejected(self):
        vector = [1.0] * 768
        vector[3] = "not-a-number"
        with pytest.raises(EmbeddingDimensionError):
            _client()._validate_vector(vector)

    def test_unnormalised_vector_is_normalised_and_reported(self):
        vector, normalised = _client()._validate_vector(_unit_vector(768, scale=7.5))
        assert normalised is True
        assert abs(math.sqrt(sum(v * v for v in vector)) - 1.0) < 1e-9


class TestInputValidation:
    def test_empty_string_rejected(self):
        with pytest.raises(EmbeddingInputError):
            _client()._validate_input("")

    def test_whitespace_only_rejected(self):
        with pytest.raises(EmbeddingInputError):
            _client()._validate_input("   \n\t ")

    def test_non_string_rejected(self):
        with pytest.raises(EmbeddingInputError):
            _client()._validate_input(123)  # type: ignore[arg-type]


class TestProviderContract:
    def test_mismatch_raises_actionable_error(self):
        contract = ProviderContract(model="nomic-embed-text:latest", dimensions=1024)
        with pytest.raises(EmbeddingDimensionError) as exc:
            _client(dimensions=768).assert_contract(contract)
        message = str(exc.value)
        assert "1024" in message
        assert "768" in message
        assert "EMBEDDING_DIMENSIONS=1024" in message

    def test_match_passes(self):
        contract = ProviderContract(model="nomic-embed-text:latest", dimensions=768)
        _client(dimensions=768).assert_contract(contract)


def _ollama_reachable() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 11434), timeout=0.5):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _ollama_reachable(), reason="Ollama provider not running")
class TestLiveProvider:
    """Executed only when the configured provider is reachable."""

    async def test_probe_reports_768(self):
        contract = await _client().probe()
        assert contract.dimensions == 768
        assert contract.family == "nomic-bert"
        assert contract.parameter_size == "137M"

    async def test_embed_returns_validated_vectors(self):
        result = await _client().embed(
            ["طلب العميل استرداد المبلغ", "The customer requested a refund"]
        )
        assert len(result.vectors) == 2
        assert result.dimensions == 768
        assert result.model == settings.EMBEDDING_MODEL
        for vector in result.vectors:
            assert len(vector) == 768
            assert abs(math.sqrt(sum(v * v for v in vector)) - 1.0) < 1e-3

    async def test_arabic_and_english_are_distinct_vectors(self):
        result = await _client().embed(["استرداد المبلغ", "refund the amount"])
        first, second = result.vectors
        cosine = sum(a * b for a, b in zip(first, second, strict=True))
        assert cosine < 0.999, (
            "identical vectors for unrelated texts would indicate a broken provider"
        )

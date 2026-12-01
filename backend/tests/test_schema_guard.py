"""Tests for the live pgvector schema guard (G12)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.embeddings import EmbeddingDimensionError, assert_live_schema_matches


class _Result:
    def __init__(self, rows: list[tuple[str, str, int]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[str, str, int]]:
        return self._rows


class _Connection:
    def __init__(self, dialect: str, rows: list[tuple[str, str, int]]) -> None:
        self.dialect = SimpleNamespace(name=dialect)
        self._rows = rows

    async def execute(self, _query) -> _Result:
        return _Result(self._rows)


class _Connect:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    async def __aenter__(self) -> _Connection:
        return self._connection

    async def __aexit__(self, *exc_info) -> bool:
        return False


class _Engine:
    def __init__(self, dialect: str, rows: list[tuple[str, str, int]]) -> None:
        self._dialect = dialect
        self._rows = rows

    def connect(self) -> _Connect:
        return _Connect(_Connection(self._dialect, self._rows))


async def test_matching_dimensions_pass() -> None:
    engine = _Engine(
        "postgresql",
        [("customers", "embedding", 768), ("documents", "embedding", 768)],
    )
    await assert_live_schema_matches(768, engine=engine)


async def test_mismatch_names_column_and_both_values() -> None:
    engine = _Engine("postgresql", [("customers", "embedding", 1536)])
    with pytest.raises(EmbeddingDimensionError) as excinfo:
        await assert_live_schema_matches(768, engine=engine)
    message = str(excinfo.value)
    assert "customers.embedding=1536" in message
    assert "768" in message


async def test_missing_vector_column_gives_clear_error() -> None:
    engine = _Engine("postgresql", [])
    with pytest.raises(EmbeddingDimensionError, match="no pgvector 'vector' columns"):
        await assert_live_schema_matches(768, engine=engine)


async def test_untyped_vector_column_gives_clear_error() -> None:
    engine = _Engine("postgresql", [("customers", "embedding", -1)])
    with pytest.raises(EmbeddingDimensionError, match="without a declared dimension"):
        await assert_live_schema_matches(768, engine=engine)


async def test_non_postgresql_is_skipped() -> None:
    engine = _Engine("sqlite", [])
    await assert_live_schema_matches(768, engine=engine)

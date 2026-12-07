"""Tests for the destructive-fixture guard (N17, R13-G).

The pytest session fixture creates and then drops every table on
``TEST_DATABASE_URL``. These tests prove it refuses anything that is not
clearly throwaway, so a misconfigured run cannot delete a pilot database.
"""

import pytest

from tests.conftest import _assert_destructive_test_database_allowed


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://u:p@localhost:5432/aiccp_test",
        "postgresql+asyncpg://u:p@localhost:5432/helix_n12v_test",
        "sqlite+aiosqlite:///:memory:",
    ],
)
def test_throwaway_databases_are_allowed(url, monkeypatch):
    monkeypatch.delenv("HELIX_ALLOW_DESTRUCTIVE_TEST_DB", raising=False)
    _assert_destructive_test_database_allowed(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://u:p@localhost:5432/aiccp",
        "postgresql+asyncpg://u:p@localhost:5432/production",
        "postgresql+asyncpg://u:p@localhost:5432/test_aiccp",
    ],
)
def test_non_throwaway_databases_are_refused(url, monkeypatch):
    monkeypatch.delenv("HELIX_ALLOW_DESTRUCTIVE_TEST_DB", raising=False)
    with pytest.raises(RuntimeError, match="destructive pytest session fixture"):
        _assert_destructive_test_database_allowed(url)


def test_opt_in_still_requires_test_in_the_name(monkeypatch):
    monkeypatch.setenv("HELIX_ALLOW_DESTRUCTIVE_TEST_DB", "1")
    _assert_destructive_test_database_allowed("postgresql+asyncpg://u:p@localhost:5432/my_test_db")
    with pytest.raises(RuntimeError, match="destructive pytest session fixture"):
        _assert_destructive_test_database_allowed(
            "postgresql+asyncpg://u:p@localhost:5432/production"
        )

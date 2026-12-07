"""Tests for the fail-closed production runtime-role guard (R13-G).

The guard refuses to start production when the connected PostgreSQL role is a
superuser or has ``BYPASSRLS``, because either silently defeats every
``tenant_isolation`` policy. These are unit tests: the connection is a stub, so
they run everywhere and prove both outcomes without a database.
"""

import pytest

from app.db.runtime_role import ROLE_QUERY, assert_runtime_role_safe


class _Result:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _Conn:
    def __init__(self, row):
        self._row = row
        self.statements: list[str] = []

    async def execute(self, statement):
        self.statements.append(str(statement))
        return _Result(self._row)


@pytest.mark.asyncio
async def test_safe_role_is_allowed():
    """NOSUPERUSER / NOBYPASSRLS (false, false) starts normally."""
    conn = _Conn((False, False))
    await assert_runtime_role_safe(conn)
    assert ROLE_QUERY in conn.statements[0]


@pytest.mark.asyncio
async def test_superuser_role_is_refused():
    with pytest.raises(RuntimeError, match="runtime role is unsafe"):
        await assert_runtime_role_safe(_Conn((True, False)))


@pytest.mark.asyncio
async def test_bypassrls_role_is_refused():
    with pytest.raises(RuntimeError, match="runtime role is unsafe"):
        await assert_runtime_role_safe(_Conn((False, True)))


@pytest.mark.asyncio
async def test_unreadable_role_row_is_refused():
    """A missing catalog row must fail closed, never be assumed safe."""
    with pytest.raises(RuntimeError, match="runtime role is unsafe"):
        await assert_runtime_role_safe(_Conn(None))

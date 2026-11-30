"""Unit tests for tenant context injection module.

Tests the PostgreSQL-specific GUC injection and reset logic without requiring
a live PostgreSQL connection. Uses mocked sessions to verify the
dialect guard prevents "no such function: set_config" errors.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tenant_context import reset_tenant_context, set_tenant_context


@pytest.fixture
def mock_session() -> AsyncSession:
    """Create a mock AsyncSession with PostgreSQL dialect."""
    session = AsyncMock(spec=AsyncSession)
    session.bind = MagicMock()
    session.bind.dialect = MagicMock()
    session.bind.dialect.name = "postgresql"
    session.execute = AsyncMock()
    return session


@pytest.fixture
def mock_session_sqlite() -> AsyncSession:
    """Create a mock AsyncSession with SQLite dialect."""
    session = AsyncMock(spec=AsyncSession)
    session.bind = MagicMock()
    session.bind.dialect = MagicMock()
    session.bind.dialect.name = "sqlite"
    session.execute = AsyncMock()
    return session


@pytest.fixture
def mock_session_pg() -> AsyncSession:
    """Create a mock AsyncSession with PostgreSQL dialect for reset tests."""
    session = AsyncMock(spec=AsyncSession)
    session.bind = MagicMock()
    session.bind.dialect = MagicMock()
    session.bind.dialect.name = "postgresql"
    session.execute = AsyncMock()
    return session


class TestSetTenantContext:
    """Tests for set_tenant_context function."""

    @pytest.mark.asyncio
    async def test_sets_tenant_context_on_postgresql(self, mock_session):
        """On PostgreSQL, calls set_config with local=true."""
        tenant_id = "550e8400-e29b-41d4-a716-446655440000"
        await set_tenant_context(mock_session, tenant_id)

        # Both the tenant id and its HMAC token are set atomically.
        assert mock_session.execute.await_count == 2
        sql_texts = [str(c.args[0]) for c in mock_session.execute.call_args_list]
        assert any("'app.tenant_id'" in t for t in sql_texts)
        assert any("'app.tenant_token'" in t for t in sql_texts)
        assert all("set_config" in t for t in sql_texts)

    @pytest.mark.asyncio
    async def test_noop_on_sqlite(self, mock_session_sqlite):
        """On SQLite, does nothing to avoid 'no such function' error."""
        tenant_id = "550e8400-e29b-41d4-a716-446655440000"
        await set_tenant_context(mock_session_sqlite, tenant_id)

        mock_session_sqlite.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_noop_on_mysql_dialect(self):
        """On MySQL dialect, does nothing."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = MagicMock()
        session.bind.dialect = MagicMock()
        session.bind.dialect.name = "mysql"
        session.execute = AsyncMock()

        await set_tenant_context(session, "550e8400-e29b-41d4-a716-446655440000")
        session.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_handles_missing_bind_gracefully(self):
        """If session.bind is None, does nothing."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = None
        session.execute = AsyncMock()

        await set_tenant_context(session, "550e8400-e29b-41d4-a716-446655440000")
        session.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_handles_attribute_error_on_bind(self):
        """If session.bind lacks dialect, does nothing."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = MagicMock()
        # No dialect attribute
        del session.bind.dialect
        session.execute = AsyncMock()

        await set_tenant_context(session, "550e8400-e29b-41d4-a716-446655440000")
        session.execute.assert_not_awaited()


class TestResetTenantContext:
    """Tests for reset_tenant_context function."""

    @pytest.mark.asyncio
    async def test_resets_context_on_postgresql(self, mock_session_pg):
        """On PostgreSQL, calls set_config with NULL."""
        await reset_tenant_context(mock_session_pg)

        assert mock_session_pg.execute.await_count == 2
        sql_texts = [str(c.args[0]) for c in mock_session_pg.execute.call_args_list]
        assert any("app.tenant_id" in t and "NULL" in t for t in sql_texts)
        assert any("app.tenant_token" in t and "NULL" in t for t in sql_texts)

    @pytest.mark.asyncio
    async def test_swallows_exceptions(self):
        """Any exception during reset is logged and swallowed."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = MagicMock()
        session.bind.dialect = MagicMock()
        session.bind.dialect.name = "postgresql"
        session.execute = AsyncMock(side_effect=Exception("connection lost"))

        # Should not raise
        await reset_tenant_context(session)

    @pytest.mark.asyncio
    async def test_reset_swallows_sqlite_errors(self):
        """Even if error raised, reset swallows it."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = MagicMock()
        session.bind.dialect = MagicMock()
        session.bind.dialect.name = "sqlite"
        session.execute = AsyncMock(side_effect=Exception("no such function: set_config"))

        # reset_tenant_context swallows all exceptions
        await reset_tenant_context(session)


class TestDialectDetection:
    """Tests for dialect detection behavior."""

    @pytest.mark.asyncio
    async def test_postgresql_dialect_detected(self, mock_session):
        """PostgreSQL dialect is properly detected."""
        await set_tenant_context(mock_session, "550e8400-e29b-41d4-a716-446655440000")
        assert mock_session.execute.await_count == 2

    @pytest.mark.asyncio
    async def test_sqlite_dialect_skipped(self, mock_session_sqlite):
        """SQLite dialect is skipped for set_tenant_context."""
        await set_tenant_context(mock_session_sqlite, "550e8400-e29b-41d4-a716-446655440000")
        mock_session_sqlite.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unknown_dialect_skipped(self):
        """Unknown dialects are skipped."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = MagicMock()
        session.bind.dialect = MagicMock()
        session.bind.dialect.name = "oracle"
        session.execute = AsyncMock()

        await set_tenant_context(session, "550e8400-e29b-41d4-a716-446655440000")
        session.execute.assert_not_awaited()


class TestParameterPassing:
    """Tests for tenant ID parameter passing."""

    @pytest.mark.asyncio
    async def test_tenant_id_passed_correctly(self, mock_session):
        """Tenant ID string is passed through to SQL as parameter."""
        tenant_id = "550e8400-e29b-41d4-a716-446655440000"
        await set_tenant_context(mock_session, tenant_id)

        all_params = [c.args[1] for c in mock_session.execute.call_args_list]
        assert any(p.get("tid") == tenant_id for p in all_params)
        assert any("tok" in p for p in all_params)


class TestNullResetParameter:
    """Tests for NULL parameter in reset function."""

    @pytest.mark.asyncio
    async def test_reset_uses_null_parameter(self, mock_session_pg):
        """Reset function passes NULL as tenant_id parameter."""
        await reset_tenant_context(mock_session_pg)

        call_args = mock_session_pg.execute.call_args
        assert call_args is not None
        # Check that the SQL has NULL
        sql_text = str(call_args.args[0])
        assert "NULL" in sql_text


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

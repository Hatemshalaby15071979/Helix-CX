"""Unit tests for tenant context injection module.

Tests the PostgreSQL-specific GUC injection and reset logic without requiring
a live PostgreSQL connection. Uses SQLite-backed sessions to verify the
dialect guard prevents "no such function: set_config" errors.
"""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text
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


class TestSetTenantContext:
    """Tests for set_tenant_context function."""

    @pytest.mark.asyncio
    async def test_sets_tenant_context_on_postgresql(self, mock_session):
        """On PostgreSQL, calls set_config with local=true."""
        tenant_id = str(uuid.uuid4())
        await set_tenant_context(mock_session, tenant_id)

        mock_session.execute.assert_awaited_once()
        call_args = mock_session.execute.call_args
        assert call_args is not None
        # Verify the SQL text contains set_config with local=true
        sql_text = str(call_args.args[0])
        assert "set_config" in sql_text
        assert "true" in sql_text.lower()  # local=true (third argument)
        # Parameters are passed as second positional argument, not kwargs
        params = call_args.args[1]
        assert params["tid"] == tenant_id

    @pytest.mark.asyncio
    async def test_noop_on_sqlite(self, mock_session_sqlite):
        """On SQLite, does nothing to avoid 'no such function' error."""
        tenant_id = str(uuid.uuid4())
        await set_tenant_context(mock_session_sqlite, tenant_id)

        mock_session_sqlite.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_noop_on_unknown_dialect(self):
        """On unknown dialects, does nothing."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = MagicMock()
        session.bind.dialect = MagicMock()
        session.bind.dialect.name = "mysql"
        session.execute = AsyncMock()

        await set_tenant_context(session, str(uuid.uuid4()))
        session.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_handles_missing_bind_gracefully(self):
        """If session.bind is None or missing, does nothing."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = None
        session.execute = AsyncMock()

        await set_tenant_context(session, str(uuid.uuid4()))
        session.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_handles_attribute_error_on_bind(self):
        """If session.bind lacks dialect.name, does nothing."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = MagicMock()
        # No dialect attribute
        del session.bind.dialect
        session.execute = AsyncMock()

        await set_tenant_context(session, str(uuid.uuid4()))
        session.execute.assert_not_awaited()


class TestResetTenantContext:
    """Tests for reset_tenant_context function."""

    @pytest.fixture
    def mock_session_pg(self) -> AsyncSession:
        """Create a mock AsyncSession with PostgreSQL dialect."""
        session = AsyncMock(spec=AsyncSession)
        session.bind = MagicMock()
        session.bind.dialect = MagicMock()
        session.bind.dialect.name = "postgresql"
        session.execute = AsyncMock()
        return session

    @pytest.mark.asyncio
    async def test_resets_context_on_postgresql(self, mock_session_pg):
        """On PostgreSQL, calls set_config with NULL and local=true."""
        await reset_tenant_context(mock_session_pg)

        mock_session_pg.execute.assert_awaited_once()
        call_args = mock_session_pg.execute.call_args
        assert call_args is not None
        sql_text = str(call_args.args[0])
        assert "set_config" in sql_text
        assert "NULL" in sql_text
        assert "true" in sql_text.lower()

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


class TestTenantContextIntegration:
    """Integration-style tests with real SQLite session."""

    @pytest.mark.asyncio
    async def test_sqlite_session_no_error(self, db_session: AsyncSession):
        """Real SQLite session: set_tenant_context should be a no-op."""
        # This should not raise "no such function: set_config"
        await set_tenant_context(db_session, str(uuid.uuid4()))
        await reset_tenant_context(db_session)

    @pytest.mark.asyncio
    async def test_tenant_id_format_preserved(self, mock_session):
        """Tenant ID string is passed through to SQL as-is."""
        tenant_id = "550e8400-e29b-41d4-a716-446655440000"
        await set_tenant_context(mock_session, tenant_id)

        call_args = mock_session.execute.call_args
        assert call_args is not None
        params = call_args.args[1]
        assert params["tid"] == tenant_id
"""Integration tests for PostgreSQL Row-Level Security tenant isolation.

These tests run against a real PostgreSQL database to verify that:
1. The helix_runtime role exists with correct attributes
2. RLS is enabled and FORCE ROW LEVEL SECURITY is applied on tenant tables
3. The app.current_tenant_id() function reads the transaction-local GUC
4. Policies enforce tenant isolation (cannot read/write across tenants)
5. Shared tables are accessible without RLS
6. Connection pooling safety: context resets between transactions
"""

import json
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.db.tenant_context import reset_tenant_context, set_tenant_context

# Use the real PostgreSQL DATABASE_URL from settings
# Expected: postgresql+asyncpg://... (not sqlite)
DATABASE_URL = settings.DATABASE_URL


@pytest_asyncio.fixture(scope="module")
async def pg_engine():
    """Create engine for PostgreSQL integration tests."""
    engine = create_async_engine(DATABASE_URL, echo=False, pool_pre_ping=True)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def pg_session(pg_engine) -> AsyncGenerator[AsyncSession, None]:
    """Create a real PostgreSQL session for each test.

    The test database runs as 'postgres' superuser. However, superusers bypass
    RLS policies by default. To properly test RLS, tests must set_role('helix_runtime')
    which has NOBYPASSRLS and is subject to the RLS policies.
    """
    async_session = sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        yield session


@pytest_asyncio.fixture
async def helix_session(pg_engine) -> AsyncGenerator[AsyncSession, None]:
    """Create a session with helix_runtime role for proper RLS enforcement.

    The helix_runtime role is created with NOBYPASSRLS, meaning RLS policies
    are enforced even when the application needs to set tenant context.
    """
    async_session = sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        # Set role to helix_runtime - this activates RLS enforcement
        await session.execute(text("SET ROLE helix_runtime"))
        try:
            yield session
        finally:
            # R1-E: idempotent, isolated teardown. If the test aborted a
            # transaction, roll back first so RESET ROLE cannot fail on an
            # already-aborted transaction.
            try:
                await session.rollback()
            except Exception:
                pass
            try:
                await session.execute(text("RESET ROLE"))
            except Exception:
                pass


@pytest_asyncio.fixture(scope="module")
async def tenant_a(pg_engine) -> str:
    """Tenant A UUID - fetch an existing tenant from the database."""
    async_session = sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        result = await session.execute(text("SELECT id FROM tenants LIMIT 1"))
        row = result.fetchone()
        if row:
            return str(row.id)
        # R1-E: idempotent — create the tenant if the DB is empty so the test
        # does not depend on pre-seeded fixtures or a prior test having run.
        created = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO tenants "
                "(id, name, domain, is_active, settings, created_at, updated_at) "
                "VALUES (:id, 'rls-test-a', 'rls-test-a.example', true, '{}'::jsonb, now(), now()) "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": str(created)},
        )
        await session.commit()
        return str(created)


@pytest_asyncio.fixture(scope="module")
async def tenant_b(pg_engine) -> str:
    """Tenant B UUID - fetch a second tenant from the database."""
    async_session = sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        result = await session.execute(text("SELECT id FROM tenants OFFSET 1 LIMIT 1"))
        row = result.fetchone()
        if row:
            return str(row.id)
        # R1-E: idempotent — create a second tenant if needed.
        created = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO tenants "
                "(id, name, domain, is_active, settings, created_at, updated_at) "
                "VALUES (:id, 'rls-test-b', 'rls-test-b.example', true, '{}'::jsonb, now(), now()) "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": str(created)},
        )
        await session.commit()
        return str(created)


@pytest_asyncio.fixture(scope="module")
async def tenant_c_nonexistent(pg_engine) -> str:
    """A UUID that is NOT a valid tenant ID for testing cross-tenant isolation.

    This is used to test that RLS policies block writes to other tenants even when
    the FK constraint would pass, and also to verify that a non-existent tenant_id
    is rejected by both FK and RLS.
    """
    return "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class TestRLSInfrastructure:
    """Tests that verify the RLS infrastructure is correctly deployed."""

    @pytest.mark.asyncio
    async def test_helix_runtime_role_exists(self, pg_session: AsyncSession):
        """Verify helix_runtime role exists with correct attributes."""
        result = await pg_session.execute(
            text("""
                SELECT rolname, rolsuper, rolbypassrls, rolreplication, rolcanlogin
                FROM pg_roles
                WHERE rolname = 'helix_runtime'
            """)
        )
        row = result.fetchone()
        assert row is not None, "helix_runtime role should exist"
        assert row.rolname == "helix_runtime"
        assert row.rolsuper is False, "helix_runtime must not be superuser"
        assert row.rolbypassrls is False, "helix_runtime must not have BYPASSRLS"
        assert row.rolreplication is False, "helix_runtime must not have REPLICATION"
        assert row.rolcanlogin is False, "helix_runtime must be NOLOGIN"

    @pytest.mark.asyncio
    async def test_app_current_tenant_id_function_exists(self, pg_session: AsyncSession):
        """Verify app.current_tenant_id() function exists and returns NULL when GUC unset."""
        result = await pg_session.execute(text("SELECT app.current_tenant_id()"))
        val = result.scalar()
        assert val is None, "app.current_tenant_id() should return NULL when GUC not set"

    @pytest.mark.asyncio
    async def test_rls_enabled_on_tenant_tables(self, pg_session: AsyncSession):
        """Verify RLS is enabled and FORCE ROW LEVEL SECURITY on all tenant tables."""
        tenant_tables = [
            "users",
            "customers",
            "conversations",
            "documents",
            "document_chunks",
            "approvals",
            "audit_events",
            "interactions",
            "support_cases",
            "refresh_tokens",
            # G7 + R1-E: voice retention tenant tables must also be RLS-isolated.
            "voice_sessions",
            "voice_connection_tickets",
            "voice_audio_artifacts",
            "retention_run_tenants",
        ]
        for table in tenant_tables:
            result = await pg_session.execute(
                text(f"""
                    SELECT relrowsecurity, relforcerowsecurity
                    FROM pg_class
                    WHERE relname = '{table}'
                """)
            )
            row = result.fetchone()
            assert row is not None, f"Table {table} should exist"
            assert row.relrowsecurity is True, f"RLS not enabled on {table}"
            assert row.relforcerowsecurity is True, f"FORCE ROW LEVEL SECURITY not set on {table}"

    @pytest.mark.asyncio
    async def test_rls_not_on_shared_tables(self, pg_session: AsyncSession):
        """Truly global tables have no RLS; parent-scoped tables must have it."""
        shared_tables = [
            "tenants",  # tenancy root, read pre-auth (see ALLOW_LIST reason)
            "embedding_models",
            "roles",
            "permissions",
        ]
        for table in shared_tables:
            result = await pg_session.execute(
                text(f"""
                    SELECT relrowsecurity, relforcerowsecurity
                    FROM pg_class
                    WHERE relname = '{table}'
                """)
            )
            row = result.fetchone()
            assert row is not None, f"Table {table} should exist"
            assert row.relrowsecurity is False, f"RLS should NOT be enabled on shared table {table}"

        # R13-A: tenant-owned through a protected parent (N9). These must be
        # protected, not shared; asserting the old "no RLS" here was the leak.
        for table in ["messages", "user_roles"]:
            row = (
                await pg_session.execute(
                    text(
                        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                        "WHERE relname = :t"
                    ),
                    {"t": table},
                )
            ).fetchone()
            assert row is not None, f"Table {table} should exist"
            assert row.relrowsecurity is True, f"RLS must be enabled on {table} (R13-A)"
            assert row.relforcerowsecurity is True, f"FORCE RLS must be enabled on {table}"


class TestTenantIsolation:
    """Tests that verify tenant isolation policies work correctly."""

    @pytest.mark.asyncio
    async def test_set_and_read_tenant_context(self, pg_session: AsyncSession, tenant_a: str):
        """Verify set_tenant_context sets the GUC and app.current_tenant_id() reads it."""
        await set_tenant_context(pg_session, tenant_a)

        result = await pg_session.execute(text("SELECT app.current_tenant_id()"))
        val = result.scalar()
        assert val == uuid.UUID(tenant_a), f"Expected {tenant_a}, got {val}"

    @pytest.mark.asyncio
    async def test_tenant_isolation_blocks_cross_tenant_read(
        self, helix_session: AsyncSession, tenant_a: str, tenant_b: str
    ):
        """A session set to tenant_a cannot read tenant_b's data."""
        # Set context to tenant_a - helix_session already has RLS enabled via SET ROLE helix_runtime
        await set_tenant_context(helix_session, tenant_a)

        # Try to read from a tenant table as tenant_b (should return 0 rows)
        # We use a raw query with a WHERE clause that would match tenant_b data
        # but the RLS policy should filter it out
        result = await helix_session.execute(
            text("SELECT count(*) FROM users WHERE tenant_id = :tid"), {"tid": tenant_b}
        )
        count = result.scalar()
        assert count == 0, "Should not see tenant_b's users when context is tenant_a"

    @pytest.mark.asyncio
    async def test_tenant_isolation_blocks_cross_tenant_write(
        self, helix_session: AsyncSession, tenant_a: str, tenant_b: str
    ):
        """A session set to tenant_a cannot write tenant_b's data."""
        await set_tenant_context(helix_session, tenant_a)

        # Try to insert a row with tenant_b's tenant_id
        # The WITH CHECK policy should reject it with a RLS violation
        # After RLS violation, transaction is in aborted state - need to rollback
        try:
            await helix_session.execute(
                text("""
                    INSERT INTO users (id, tenant_id, email, password_hash, full_name,
                    is_active, is_verified, created_at, token_version,
                    failed_login_attempts, preferences, settings)
                    VALUES (:id, :tid, :email, :hp, :fn, :ia, :iv, :ca, :tv, :fli, :pref, :sett)
                """),
                {
                    "id": str(uuid.uuid4()),
                    "tid": tenant_b,
                    "email": "cross-tenant@test.com",
                    "hp": "hash",
                    "fn": "Cross Tenant",
                    "ia": True,
                    "iv": True,
                    "ca": datetime(2024, 1, 15, 10, 0, 0, tzinfo=UTC),
                    "tv": 1,
                    "fli": 0,
                    "pref": json.dumps({}),
                    "sett": json.dumps({}),
                },
            )
            await helix_session.commit()
            pytest.fail("Should have raised DBAPIError for RLS violation")
        except DBAPIError:
            # Transaction is aborted after RLS violation, rollback to recover
            await helix_session.rollback()

    @pytest.mark.asyncio
    async def test_tenant_isolation_allows_own_tenant_operations(
        self, helix_session: AsyncSession, tenant_a: str
    ):
        """A session can read/write its own tenant's data."""
        await set_tenant_context(helix_session, tenant_a)

        # Insert a test user for tenant_a
        test_user_id = str(uuid.uuid4())
        test_email = f"own-tenant-{test_user_id[:8]}@test.com"
        await helix_session.execute(
            text("""
                INSERT INTO users (id, tenant_id, email, password_hash, full_name,
                is_active, is_verified, created_at, token_version,
                failed_login_attempts, preferences, settings)
                VALUES (:id, :tid, :email, :hp, :fn, :ia, :iv, :ca, :tv, :fli, :pref, :sett)
            """),
            {
                "id": test_user_id,
                "tid": tenant_a,
                "email": test_email,
                "hp": "hash",
                "fn": "Own Tenant",
                "ia": True,
                "iv": True,
                "ca": datetime(2024, 1, 15, 10, 0, 0, tzinfo=UTC),
                "tv": 1,
                "fli": 0,
                "pref": json.dumps({}),
                "sett": json.dumps({}),
            },
        )
        await helix_session.commit()

        # Re-set tenant context (necessary after commit - GUC is transaction-local)
        await set_tenant_context(helix_session, tenant_a)

        # Read it back
        result = await helix_session.execute(
            text("SELECT email FROM users WHERE id = :id"), {"id": test_user_id}
        )
        row = result.fetchone()
        assert row is not None
        assert row.email == test_email

        # Clean up - delete the test user
        await helix_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": test_user_id})
        await helix_session.commit()

    # helix_session fixture teardown runs `RESET ROLE`; ensure no aborted
    # transaction lingers before it does (R1-E: isolated, idempotent teardown).
    # (commit above clears it)


class TestConnectionPoolingSafety:
    """Tests that verify tenant context resets properly between transactions."""

    @pytest.mark.asyncio
    async def test_context_resets_after_transaction_rollback(
        self, pg_session: AsyncSession, tenant_a: str, tenant_b: str
    ):
        """After rollback, the GUC is cleared (transaction-local behavior)."""
        await set_tenant_context(pg_session, tenant_a)
        await pg_session.rollback()

        result = await pg_session.execute(text("SELECT app.current_tenant_id()"))
        val = result.scalar()
        assert val is None, "GUC should be NULL after rollback (transaction-local)"

    @pytest.mark.asyncio
    async def test_reset_tenant_context_clears_guc(self, pg_session: AsyncSession, tenant_a: str):
        """reset_tenant_context clears the GUC."""
        await set_tenant_context(pg_session, tenant_a)
        await reset_tenant_context(pg_session)

        result = await pg_session.execute(text("SELECT app.current_tenant_id()"))
        val = result.scalar()
        assert val is None, "GUC should be NULL after reset"

    @pytest.mark.asyncio
    async def test_new_session_starts_clean(self, pg_engine, tenant_a: str):
        """A fresh session should not inherit GUC from a previous session."""
        # Session 1: set context
        async_session = sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
        async with async_session() as session1:
            await set_tenant_context(session1, tenant_a)
            await session1.commit()

        # Session 2: fresh connection from pool - should NOT have the GUC
        async with async_session() as session2:
            result = await session2.execute(text("SELECT app.current_tenant_id()"))
            val = result.scalar()
            assert val is None, "New session should not inherit GUC from pooled connection"


class TestSharedTablesAccessible:
    """Tests that shared tables are accessible without RLS interference."""

    @pytest.mark.asyncio
    async def test_tenants_table_accessible_without_context(self, pg_session: AsyncSession):
        """tenants table should be readable without tenant context set."""
        # Do NOT set tenant context
        result = await pg_session.execute(text("SELECT count(*) FROM tenants"))
        count = result.scalar()
        assert count >= 0, "Should be able to read tenants table without context"

    @pytest.mark.asyncio
    async def test_roles_table_accessible(self, pg_session: AsyncSession):
        """roles table should be readable."""
        result = await pg_session.execute(text("SELECT count(*) FROM roles"))
        count = result.scalar()
        assert count >= 0

    @pytest.mark.asyncio
    async def test_permissions_table_accessible(self, pg_session: AsyncSession):
        """permissions table should be readable."""
        result = await pg_session.execute(text("SELECT count(*) FROM permissions"))
        count = result.scalar()
        assert count >= 0


class TestGUCBehavior:
    """Tests for the specific GUC behavior."""

    @pytest.mark.asyncio
    async def test_guc_is_transaction_local(self, pg_engine, tenant_a: str, tenant_b: str):
        """The GUC value is local to the transaction (set_config with is_local=true)."""
        async_session = sessionmaker(pg_engine, class_=AsyncSession, expire_on_commit=False)
        async with async_session() as session:
            await set_tenant_context(session, tenant_a)

            # Within the transaction, change tenant context. Under the HMAC
            # design BOTH the tenant id and its matching token must be set;
            # setting the id alone fails closed (returns NULL).
            from app.db.tenant_hmac import mint_tenant_token

            await session.execute(
                text("SELECT set_config('app.tenant_id', :tid, true)"),
                {"tid": tenant_b},
            )
            await session.execute(
                text("SELECT set_config('app.tenant_token', :tok, true)"),
                {"tok": mint_tenant_token(tenant_b)},
            )
            result = await session.execute(text("SELECT app.current_tenant_id()"))
            val = result.scalar()
            assert val == uuid.UUID(tenant_b), (
                "authenticated context should change within transaction"
            )

            # Rollback - GUC should be cleared (transaction-local = NULL after rollback)
            await session.rollback()
            result = await session.execute(text("SELECT app.current_tenant_id()"))
            val = result.scalar()
            assert val is None, "GUC should be NULL after rollback (transaction-local)"

    @pytest.mark.asyncio
    async def test_guc_empty_string_returns_null(self, pg_session: AsyncSession):
        """Setting GUC to empty string should make app.current_tenant_id() return NULL."""
        await pg_session.execute(text("SELECT set_config('app.tenant_id', '', true)"))
        result = await pg_session.execute(text("SELECT app.current_tenant_id()"))
        val = result.scalar()
        assert val is None, "Empty string GUC should return NULL"


class TestRLSPoliciesExist:
    """Verify the RLS policies were created correctly."""

    @pytest.mark.asyncio
    async def test_tenant_isolation_policy_exists_on_all_tenant_tables(
        self, pg_session: AsyncSession
    ):
        """Verify tenant_isolation policy exists on each tenant table."""
        tenant_tables = [
            "users",
            "customers",
            "conversations",
            "documents",
            "document_chunks",
            "approvals",
            "audit_events",
            "interactions",
            "support_cases",
            "refresh_tokens",
        ]
        for table in tenant_tables:
            result = await pg_session.execute(
                text(f"""
                    SELECT polname, polcmd, polpermissive
                    FROM pg_policy
                    WHERE polrelid = '{table}'::regclass
                    AND polname = 'tenant_isolation'
                """)
            )
            row = result.fetchone()
            assert row is not None, f"tenant_isolation policy missing on {table}"
            assert row.polcmd == b"*", f"Policy on {table} should be FOR ALL (cmd='*')"
            assert row.polpermissive is True, f"Policy on {table} should be PERMISSIVE"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class TestRetentionTenantIdsSecurity:
    """R1-A: app.retention_tenant_ids() hardening (security check, not manual SET ROLE)."""

    async def test_retention_tenant_ids_is_pinned_definer(self, pg_session: AsyncSession):
        row = (
            await pg_session.execute(
                text("""
                    SELECT prosecdef,
                           pg_get_functiondef(oid) AS def,
                           proacl::text AS acl,
                           (SELECT proowner::regrole::text FROM pg_proc WHERE oid = p.oid) AS owner
                    FROM pg_proc p
                    WHERE proname = 'retention_tenant_ids' AND pronamespace = 'app'::regnamespace
                """)
            )
        ).fetchone()
        assert row is not None, "app.retention_tenant_ids() not found"
        assert row.prosecdef is True, "must be SECURITY DEFINER"
        assert "SET search_path TO 'public', 'pg_temp'" in getattr(row, "def"), (
            "search_path must be pinned; got: {}".format(getattr(row, "def"))
        )
        assert "'pg_temp'" in getattr(row, "def"), "pg_temp must not be writable-search-path"
        assert "SELECT id FROM public.tenants" in getattr(row, "def"), "must return only tenant ids"
        assert row.acl is not None and "{postgres=X" in row.acl
        assert "=X/postgres" in row.acl

    async def test_retention_tenant_ids_revoked_from_public(self, pg_session: AsyncSession):
        can_public = (
            await pg_session.execute(
                text(
                    "SELECT has_function_privilege("
                    "'public', 'app.retention_tenant_ids()', 'execute')"
                )
            )
        ).scalar_one()
        assert can_public is False, "PUBLIC must not be able to execute retention_tenant_ids()"

    async def test_retention_tenant_ids_unrelated_role_cannot_execute(self, pg_engine):
        """Create a probe role and prove it cannot reach the function."""
        probe = f"retention_probe_{uuid.uuid4().hex[:8]}"
        # Role DDL needs the owner (the runtime role cannot CREATE ROLE);
        # use the owner URL when configured, like the fixtures do.
        import os as _os

        _owner_url = _os.environ.get("TEST_DATABASE_URL") or DATABASE_URL
        _owner_engine = create_async_engine(_owner_url)
        # ``pg_session`` and ``pg_engine`` share the pool; ensure we are not
        # left on a connection where SET ROLE was applied.
        async with _owner_engine.begin() as conn:
            await conn.execute(text("RESET ROLE"))
            await conn.execute(text(f'CREATE ROLE "{probe}" NOSUPERUSER NOLOGIN'))
        try:
            # Permission must be denied.  We assert the DB raises; we do not
            # inspect inside the aborted transaction, which would itself raise.
            blocked = False
            try:
                async with pg_engine.begin() as conn:
                    await conn.execute(text(f'SET ROLE "{probe}"'))
                    await conn.execute(text("SELECT count(*) FROM app.retention_tenant_ids()"))
            except DBAPIError:
                blocked = True
            assert blocked, "unrelated role executed retention_tenant_ids()"
        finally:
            async with _owner_engine.begin() as conn:
                await conn.execute(text("RESET ROLE"))
                await conn.execute(text(f'DROP ROLE IF EXISTS "{probe}"'))
            await _owner_engine.dispose()

    async def test_retention_tenant_ids_execute_only_granted_roles(self, pg_session: AsyncSession):
        rows = (
            await pg_session.execute(
                text("""
                    SELECT grantee FROM information_schema.routine_privileges
                    WHERE routine_schema='app' AND routine_name='retention_tenant_ids'
                      AND privilege_type='EXECUTE'
                    ORDER BY grantee
                """)
            )
        ).fetchall()
        grantees = {r.grantee for r in rows}
        assert grantees <= {"postgres", "helix_runtime", "helix_runtime_test"}, (
            f"unexpected EXECUTE grantees: {grantees}"
        )
        assert "public" not in {g.lower() for g in grantees}
        assert "helix_runtime" in grantees, "runtime role must have EXECUTE"

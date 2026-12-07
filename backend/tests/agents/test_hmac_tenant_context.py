"""Tests for the HMAC-authenticated tenant-context boundary (P4.2.7).

Unit tests always run. Real-PostgreSQL integration tests only run when
``TEST_HMAC_DATABASE_URL`` points at an isolated database migrated to the P4
HMAC revision, with ``TEST_HMAC_RUNTIME_URL`` giving the non-superuser runtime
credentials. They never touch the shared development database.
"""

from __future__ import annotations

import os
import uuid

import pytest

# --- Unit tests -----------------------------------------------------------


def test_mint_tenant_token_is_deterministic_and_binding():
    from app.db.tenant_hmac import mint_tenant_token

    tid = str(uuid.uuid4())
    token = mint_tenant_token(tid)
    assert token == mint_tenant_token(tid)
    assert token != mint_tenant_token(str(uuid.uuid4()))
    assert len(token) == 64
    int(token, 16)  # valid hex


@pytest.mark.asyncio
async def test_set_tenant_context_sets_id_and_token(db_session, test_tenant, monkeypatch):
    """The SQLAlchemy path must set both GUCs (id + HMAC token) atomically."""
    from app.db import tenant_context as tc

    calls: list[tuple[str, dict]] = []

    class _FakeResult:
        pass

    class _FakeSession:
        class bind:  # noqa: N801 - mirrors SQLAlchemy's session.bind attribute
            class dialect:  # noqa: N801 - mirrors SQLAlchemy's session.bind.dialect attribute
                name = "postgresql"

        async def execute(self, statement, params=None):
            calls.append((str(statement), params or {}))
            return _FakeResult()

    await tc.set_tenant_context(_FakeSession(), str(test_tenant.id))
    texts = [c[0] for c in calls]
    assert any("app.tenant_id" in t for t in texts)
    assert any("app.tenant_token" in t for t in texts)


@pytest.mark.asyncio
async def test_reset_tenant_context_clears_both(db_session, test_tenant, monkeypatch):
    from app.db import tenant_context as tc

    calls: list[str] = []

    class _FakeResult:
        pass

    class _FakeSession:
        async def execute(self, statement, params=None):
            calls.append(str(statement))
            return _FakeResult()

    await tc.reset_tenant_context(_FakeSession())
    assert any("app.tenant_id" in c for c in calls)
    assert any("app.tenant_token" in c for c in calls)


# --- Real PostgreSQL integration tests ------------------------------------


async def _ensure_runtime_grants(admin_url: str) -> None:
    """Grant the test runtime role the DML/schema rights it needs.

    The full-suite conftest recreates tables via ``create_all``, which drops
    ad-hoc grants, so each integration test re-establishes them. The secret
    table is explicitly revoked.
    """
    import asyncpg

    dsn = admin_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = await asyncpg.connect(dsn, timeout=5)
    try:
        await conn.execute("GRANT USAGE ON SCHEMA public, app TO helix_runtime_test")
        for table in ("customers", "checkpoints", "checkpoint_writes", "checkpoint_blobs"):
            await conn.execute(
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO helix_runtime_test"
            )
        # The application sign-in path also touches these tenant-scoped tables
        # (users for lockout counters, refresh_tokens on issue, and the eager
        # selectin relationships on User).
        for table in ("users", "refresh_tokens"):
            await conn.execute(
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO helix_runtime_test"
            )
        for table in ("tenants", "roles", "user_roles", "conversations", "messages"):
            await conn.execute(f"GRANT SELECT ON {table} TO helix_runtime_test")
        await conn.execute("REVOKE ALL ON app.tenant_auth_secret FROM helix_runtime_test")
    finally:
        await conn.close()


def _urls():
    admin = os.environ.get("TEST_HMAC_DATABASE_URL")
    runtime = os.environ.get("TEST_HMAC_RUNTIME_URL")
    if not admin or not runtime:
        pytest.skip("HMAC integration DB not configured")
    return admin, runtime


@pytest.mark.asyncio
async def test_pg_hmac_business_rls_blocks_spoofing():
    admin_url, runtime_url = _urls()
    import asyncpg

    from app.db.tenant_hmac import mint_tenant_token

    admin_url = admin_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    await _ensure_runtime_grants(admin_url)
    admin = await asyncpg.connect(admin_url, timeout=5)
    ta, tb = uuid.uuid4(), uuid.uuid4()
    ca, cb = uuid.uuid4(), uuid.uuid4()
    da, db = uuid.uuid4().hex[:8], uuid.uuid4().hex[:8]
    try:
        await admin.execute(
            "INSERT INTO tenants(id,name,domain,settings,is_active,created_at,updated_at) "
            "VALUES($1,'a',$3,'{}'::json,true,now(),now()),($2,'b',$4,'{}'::json,true,now(),now()) "
            "ON CONFLICT DO NOTHING",
            ta,
            tb,
            f"{da}.test",
            f"{db}.test",
        )
        await admin.execute(
            "INSERT INTO customers(id,tenant_id,name,is_active,customer_type,preferred_language,"
            "preferred_channel,status,created_at,updated_at,metadata,tags) "
            "VALUES($1,$2,'A',true,'individual','ar','chat','active',now(),now(),'{}'::json,'[]'::json),"
            "($3,$4,'B',true,'individual','ar','chat','active',now(),now(),'{}'::json,'[]'::json)",
            ca,
            ta,
            cb,
            tb,
        )
    finally:
        await admin.close()

    runtime = await asyncpg.connect(runtime_url, timeout=5)
    try:
        # Spoof victim tenant with a forged token -> fail closed.
        await runtime.execute("SELECT set_config('app.tenant_id',$1,false)", str(tb))
        await runtime.execute("SELECT set_config('app.tenant_token',$1,false)", "f" * 64)
        assert len(await runtime.fetch("SELECT id FROM customers")) == 0

        # Legitimate tenant token -> sees only own rows.
        await runtime.execute("SELECT set_config('app.tenant_id',$1,false)", str(ta))
        await runtime.execute(
            "SELECT set_config('app.tenant_token',$1,false)", mint_tenant_token(str(ta))
        )
        assert [r["name"] for r in await runtime.fetch("SELECT name FROM customers")] == ["A"]
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_pg_hmac_checkpoint_rls_blocks_spoofing():
    admin_url, runtime_url = _urls()
    import asyncpg

    from app.db.tenant_hmac import mint_tenant_token

    admin_url = admin_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    await _ensure_runtime_grants(admin_url)
    admin = await asyncpg.connect(admin_url, timeout=5)
    ta, tb = uuid.uuid4(), uuid.uuid4()
    thr_a = f"agent-{ta}-{uuid.uuid4()}-t0"
    try:
        await admin.execute(
            "INSERT INTO checkpoints(thread_id,checkpoint_ns,checkpoint_id,type,"
            "checkpoint,metadata) "
            "VALUES($1,'',$2,'json','{}'::jsonb,'{}'::jsonb)",
            thr_a,
            str(uuid.uuid4()),
        )
    finally:
        await admin.close()

    runtime = await asyncpg.connect(runtime_url, timeout=5)
    try:
        await runtime.execute("SELECT set_config('app.tenant_id',$1,false)", str(tb))
        await runtime.execute("SELECT set_config('app.tenant_token',$1,false)", "f" * 64)
        assert len(await runtime.fetch("SELECT thread_id FROM checkpoints")) == 0
        assert (
            len(await runtime.fetch("SELECT thread_id FROM checkpoints WHERE thread_id=$1", thr_a))
            == 0
        )

        await runtime.execute("SELECT set_config('app.tenant_id',$1,false)", str(ta))
        await runtime.execute(
            "SELECT set_config('app.tenant_token',$1,false)", mint_tenant_token(str(ta))
        )
        rows = await runtime.fetch("SELECT thread_id FROM checkpoints WHERE thread_id=$1", thr_a)
        assert len(rows) == 1
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_pg_hmac_startup_validator_with_runtime_credentials():
    admin_url, runtime_url = _urls()
    await _ensure_runtime_grants(admin_url)
    from app.db.tenant_context_validation import validate_tenant_context_mechanism

    results = await validate_tenant_context_mechanism(runtime_url)
    assert all(results.values()), results


@pytest.mark.asyncio
async def test_pg_app_login_under_runtime_role():
    """The sign-in path itself must work as the least-privilege role.

    The tests above prove the RLS policies with raw SQL. This one calls
    ``authenticate_user`` — the single implementation behind ``/auth/token``
    and the HTMX login route — as a NOSUPERUSER/NOBYPASSRLS role. Before
    R13-D it returned zero candidate rows under RLS and refused a correct
    credential (N12).
    """
    admin_url, runtime_url = _urls()
    import asyncpg

    from app.core.security import get_password_hash
    from app.services.authentication import AuthenticationError, authenticate_user

    admin_url = admin_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    await _ensure_runtime_grants(admin_url)

    tenant_id = uuid.uuid4()
    domain = f"{uuid.uuid4().hex[:10]}.test"
    email = f"login-{uuid.uuid4().hex[:8]}@example.test"
    admin = await asyncpg.connect(admin_url, timeout=5)
    try:
        await admin.execute(
            "INSERT INTO tenants(id,name,domain,settings,is_active,created_at,updated_at) "
            "VALUES($1,'runtime-login',$2,'{}'::json,true,now(),now())",
            tenant_id,
            domain,
        )
        await admin.execute(
            "INSERT INTO users(id,tenant_id,email,password_hash,full_name,is_active,"
            "is_verified,created_at,failed_login_attempts,token_version,preferences,settings) "
            "VALUES($1,$2,$3,$4,'Runtime Login',true,false,now(),0,1,'{}'::json,'{}'::json)",
            uuid.uuid4(),
            tenant_id,
            email,
            get_password_hash("Password123!"),
        )
    finally:
        await admin.close()

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_async_engine(runtime_url)
    try:
        async with sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
            user = await authenticate_user(
                session, email=email, password="Password123!", tenant=domain
            )
            assert user.email == email
            assert str(user.tenant_id) == str(tenant_id)
            assert user.last_login is not None

            # The same address under a different tenant must not authenticate.
            with pytest.raises(AuthenticationError):
                await authenticate_user(
                    session,
                    email=email,
                    password="Password123!",
                    tenant=f"{uuid.uuid4().hex[:10]}.test",
                )
    finally:
        await engine.dispose()

"""Runtime-role integration suite (R13-G; closes N15).

Runs the application and the database as the least-privilege runtime role —
the production role name ``helix_runtime`` in CI, ``helix_runtime_test``
locally — and proves, from the catalog rather than a hand-written list:

* the connected role is NOSUPERUSER / NOBYPASSRLS and the startup guard
  accepts it while refusing the superuser;
* sign-in, refresh rotation and replay detection, logout, a cross-tenant
  access token and a forged tenant context all behave under that role;
* for **every** table the runtime can write, a tenant-A context cannot read,
  update, delete or insert a tenant-B row, and a forged or absent context sees
  nothing;
* for every tenant table the runtime cannot write, INSERT is denied by
  privilege;
* the checkpoint tables enforce their ``thread_id`` prefix policy on writes.

The suite needs a migrated database and a runtime login. It is collected only
when ``HELIX_RUNTIME_INTEGRATION`` is set (see ``tests/conftest.py``) so the
superuser suite neither runs it nor pays a skip.
"""

from __future__ import annotations

import datetime as dt
import os
import uuid

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.security import create_access_token, get_password_hash
from app.db.tenant_hmac import mint_tenant_token

# --- URLs and connections -------------------------------------------------


def _dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _urls() -> tuple[str, str]:
    admin = os.environ.get("TEST_HMAC_DATABASE_URL")
    runtime = os.environ.get("TEST_HMAC_RUNTIME_URL")
    if not admin or not runtime:
        pytest.fail(
            "the runtime-role suite needs TEST_HMAC_DATABASE_URL (owner) and "
            "TEST_HMAC_RUNTIME_URL (least-privilege runtime login)"
        )
    return admin, runtime


@pytest_asyncio.fixture(scope="module")
async def admin_dsn() -> str:
    admin, _ = _urls()
    return _dsn(admin)


@pytest_asyncio.fixture(scope="module")
async def runtime_dsn() -> str:
    _, runtime = _urls()
    return _dsn(runtime)


@pytest_asyncio.fixture(scope="module")
async def admin_conn(admin_dsn):
    conn = await asyncpg.connect(admin_dsn, timeout=10)
    yield conn
    await conn.close()


@pytest_asyncio.fixture(scope="module")
async def runtime_conn(runtime_dsn):
    conn = await asyncpg.connect(runtime_dsn, timeout=10)
    yield conn
    await conn.close()


@pytest_asyncio.fixture(scope="module")
async def runtime_engine(runtime_dsn):
    engine = create_async_engine(runtime_dsn)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(scope="module")
async def admin_engine(admin_dsn):
    engine = create_async_engine(admin_dsn)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(scope="module")
async def runtime_sessionmaker(runtime_engine):
    return sessionmaker(runtime_engine, class_=AsyncSession, expire_on_commit=False)


# --- Catalog helpers ------------------------------------------------------


async def _required_columns(conn, table: str) -> list[tuple[str, str, str]]:
    rows = await conn.fetch(
        """
        SELECT column_name, data_type, udt_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
          AND is_nullable = 'NO' AND column_default IS NULL
          AND is_identity = 'NO' AND is_generated = 'NEVER'
        ORDER BY ordinal_position
        """,
        table,
    )
    return [(r["column_name"], r["data_type"], r["udt_name"]) for r in rows]


async def _writable_tables(conn, role: str) -> list[str]:
    rows = await conn.fetch(
        """
        SELECT DISTINCT table_name
        FROM information_schema.role_table_grants
        WHERE grantee = $1 AND table_schema = 'public'
          AND privilege_type IN ('INSERT', 'UPDATE', 'DELETE')
        ORDER BY table_name
        """,
        role,
    )
    return [r["table_name"] for r in rows]


async def _tenant_tables(conn) -> list[str]:
    rows = await conn.fetch(
        """
        SELECT c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r'
          AND EXISTS (
              SELECT 1 FROM pg_attribute a
              WHERE a.attrelid = c.oid AND a.attname = 'tenant_id'
                AND NOT a.attisdropped
          )
        ORDER BY c.relname
        """
    )
    return [r["relname"] for r in rows]


def _value_for(name: str, data_type: str, udt_name: str, tenant_id) -> object:
    if name == "tenant_id":
        return str(tenant_id)
    if data_type == "uuid" or udt_name == "uuid":
        return str(uuid.uuid4())
    if data_type in {"character varying", "text", "character", "name"}:
        # Short, unique enough for per-tenant unique indexes; no CHECK
        # constraints exist on these tables, so the value need not be semantic.
        return f"r13g{uuid.uuid4().hex[:6]}"
    if data_type in {"integer", "smallint", "bigint", "numeric", "double precision", "real"}:
        return 0
    if data_type == "boolean":
        return False
    if data_type in {"timestamp with time zone", "timestamp without time zone"}:
        return dt.datetime.now(dt.UTC)
    if data_type == "date":
        return dt.date.today()
    if data_type in {"json", "jsonb"}:
        return "{}"
    if data_type == "bytea":
        return b""
    if data_type == "ARRAY":
        return []
    return f"r13g{uuid.uuid4().hex[:6]}"


async def _build_insert(conn, table: str, tenant_id) -> tuple[str, list[object]]:
    columns = await _required_columns(conn, table)
    names = [c[0] for c in columns]
    params = [_value_for(*c, tenant_id) for c in columns]
    placeholders = ", ".join(f"${i + 1}" for i in range(len(names)))
    sql = f'INSERT INTO "{table}" ({", ".join(names)}) VALUES ({placeholders})'
    return sql, params


async def _seed_row(conn, table: str, tenant_id) -> None:
    """Insert one probe row for ``tenant_id``.

    Foreign-key triggers are disabled for the insert so a generic probe row
    does not need the whole dependency graph. The connection is the owner
    (superuser); RLS is bypassed for it regardless.
    """
    sql, params = await _build_insert(conn, table, tenant_id)
    await conn.execute("SET session_replication_role = replica")
    try:
        await conn.execute(sql, *params)
    finally:
        await conn.execute("SET session_replication_role = origin")


async def _set_context(conn, tenant_id, *, forged: bool = False) -> None:
    if tenant_id is None:
        await conn.execute("SELECT set_config('app.tenant_id', '', false)")
        await conn.execute("SELECT set_config('app.tenant_token', '', false)")
        return
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", str(tenant_id))
    token = "f" * 64 if forged else mint_tenant_token(str(tenant_id))
    await conn.execute("SELECT set_config('app.tenant_token', $1, false)", token)


# --- Identity fixtures ----------------------------------------------------


@pytest_asyncio.fixture
async def identity(admin_conn) -> dict[str, object]:
    """Tenant A with an active user, plus a second tenant for cross-tenant."""
    ta, tb = uuid.uuid4(), uuid.uuid4()
    domain_a = f"r13g-{ta.hex[:10]}.test"
    domain_b = f"r13g-{tb.hex[:10]}.test"
    for tid, domain in ((ta, domain_a), (tb, domain_b)):
        await admin_conn.execute(
            "INSERT INTO tenants(id,name,domain,settings,is_active,created_at,updated_at) "
            "VALUES($1,$2,$3,'{}'::json,true,now(),now())",
            tid,
            f"r13g-{tid.hex[:8]}",
            domain,
        )
    email = f"r13g-{uuid.uuid4().hex[:8]}@example.test"
    password = "RuntimePass123!"
    user_id = uuid.uuid4()
    await admin_conn.execute(
        "INSERT INTO users(id,tenant_id,email,password_hash,full_name,is_active,"
        "is_verified,created_at,failed_login_attempts,token_version,preferences,settings) "
        "VALUES($1,$2,$3,$4,'R13G User',true,false,now(),0,1,'{}'::json,'{}'::json)",
        user_id,
        ta,
        email,
        get_password_hash(password),
    )
    return {
        "tenant_a": ta,
        "tenant_b": tb,
        "domain_a": domain_a,
        "domain_b": domain_b,
        "user_id": user_id,
        "email": email,
        "password": password,
    }


@pytest_asyncio.fixture
async def client(runtime_sessionmaker):
    from httpx import ASGITransport, AsyncClient

    from app.db import get_session
    from app.main import app

    async def _override():
        async with runtime_sessionmaker() as session:
            yield session

    app.dependency_overrides[get_session] = _override
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.pop(get_session, None)


async def _login(client, email: str, password: str, tenant: str | None = None):
    params = {"tenant": tenant} if tenant else None
    return await client.post(
        "/api/v1/auth/token",
        params=params,
        data={"username": email, "password": password},
    )


# --- Role and guard -------------------------------------------------------


@pytest.mark.asyncio
async def test_runtime_role_is_least_privilege(runtime_conn):
    row = await runtime_conn.fetchrow(
        "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    )
    assert row is not None
    assert row["rolsuper"] is False, "runtime role must not be superuser"
    assert row["rolbypassrls"] is False, "runtime role must not have BYPASSRLS"


@pytest.mark.asyncio
async def test_guard_allows_runtime_and_refuses_owner(runtime_engine, admin_engine):
    from app.db.runtime_role import assert_runtime_role_safe

    async with runtime_engine.connect() as conn:
        await assert_runtime_role_safe(conn)

    with pytest.raises(RuntimeError, match="runtime role is unsafe"):
        async with admin_engine.connect() as conn:
            await assert_runtime_role_safe(conn)


# --- Login matrix (pytest cases, not a shell script) ----------------------


@pytest.mark.asyncio
async def test_login_success(client, identity):
    r = await _login(client, identity["email"], identity["password"], identity["domain_a"])
    assert r.status_code == 200, r.text
    tokens = r.json()
    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    assert me.status_code == 200, me.text
    assert me.json()["email"] == identity["email"]


@pytest.mark.asyncio
async def test_login_wrong_password(client, identity):
    r = await _login(client, identity["email"], "wrong-password", identity["domain_a"])
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_login_unknown_user(client, identity):
    r = await _login(
        client, f"nobody-{uuid.uuid4().hex[:8]}@example.test", "x", identity["domain_a"]
    )
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_login_deactivated_user(client, admin_conn, identity):
    email = f"disabled-{uuid.uuid4().hex[:8]}@example.test"
    await admin_conn.execute(
        "INSERT INTO users(id,tenant_id,email,password_hash,full_name,is_active,"
        "is_verified,created_at,failed_login_attempts,token_version,preferences,settings) "
        "VALUES($1,$2,$3,$4,'Disabled',false,false,now(),0,1,'{}'::json,'{}'::json)",
        uuid.uuid4(),
        identity["tenant_a"],
        email,
        get_password_hash("RuntimePass123!"),
    )
    r = await _login(client, email, "RuntimePass123!", identity["domain_a"])
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_refresh_rotation_and_replay_detection(client, identity):
    r = await _login(client, identity["email"], identity["password"], identity["domain_a"])
    assert r.status_code == 200, r.text
    first = r.json()

    rotated = await client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert rotated.status_code == 200, rotated.text

    # Replaying the old refresh token is treated as theft: it revokes the
    # rotated token too and bumps token_version.
    replay = await client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert replay.status_code == 401
    after = await client.post(
        "/api/v1/auth/token/refresh",
        json={"refresh_token": rotated.json()["refresh_token"]},
    )
    assert after.status_code == 401


@pytest.mark.asyncio
async def test_logout_revokes_refresh(client, identity):
    r = await _login(client, identity["email"], identity["password"], identity["domain_a"])
    assert r.status_code == 200, r.text
    tokens = r.json()
    out = await client.post("/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]})
    assert out.status_code == 204
    replay = await client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert replay.status_code == 401


@pytest.mark.asyncio
async def test_cross_tenant_access_token_refused(client, identity):
    token = create_access_token(
        user_id=identity["user_id"],
        tenant_id=identity["tenant_b"],
        token_version=1,
        roles=[],
    )
    r = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code in {401, 403}


@pytest.mark.asyncio
async def test_forged_context_sees_no_users(runtime_conn, identity):
    await _set_context(runtime_conn, identity["tenant_a"], forged=True)
    count = await runtime_conn.fetchval(
        "SELECT count(*) FROM users WHERE tenant_id = $1", identity["tenant_a"]
    )
    assert count == 0, "a forged tenant token must not expose any user"
    await _set_context(runtime_conn, None)


# --- Write-side RLS for every writable table ------------------------------


async def _check_writable_table(admin, runtime, table: str) -> None:
    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    await _seed_row(admin, table, tenant_b)

    await _set_context(runtime, tenant_a)
    count = await runtime.fetchval(
        f'SELECT count(*) FROM "{table}" WHERE tenant_id = $1', str(tenant_b)
    )
    assert count == 0, "cross-tenant read returned rows"

    # Tables the app never updates/deletes (dsr_requests is INSERT-only,
    # consent_records has no DELETE) deny by privilege instead — that is
    # also a correct denial, just a different mechanism. Assert per-privilege.
    privs = {
        r["privilege_type"]
        for r in await runtime.fetch(
            "SELECT privilege_type FROM information_schema.role_table_grants "
            "WHERE grantee = current_user AND table_schema='public' AND table_name=$1",
            table,
        )
    }
    if "UPDATE" in privs:
        updated = await runtime.execute(
            f'UPDATE "{table}" SET tenant_id = tenant_id WHERE tenant_id = $1', str(tenant_b)
        )
        assert updated.endswith(" 0"), f"cross-tenant UPDATE affected rows ({updated})"
    else:
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            await runtime.execute(
                f'UPDATE "{table}" SET tenant_id = tenant_id WHERE tenant_id = $1',
                str(tenant_b),
            )
    if "DELETE" in privs:
        deleted = await runtime.execute(
            f'DELETE FROM "{table}" WHERE tenant_id = $1', str(tenant_b)
        )
        assert deleted.endswith(" 0"), f"cross-tenant DELETE affected rows ({deleted})"
    else:
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            await runtime.execute(f'DELETE FROM "{table}" WHERE tenant_id = $1', str(tenant_b))

    sql, params = await _build_insert(admin, table, tenant_b)
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        await runtime.execute(sql, *params)

    await _set_context(runtime, tenant_b, forged=True)
    assert await runtime.fetchval(f'SELECT count(*) FROM "{table}"') == 0, (
        "a forged context returned rows"
    )

    await _set_context(runtime, None)
    assert await runtime.fetchval(f'SELECT count(*) FROM "{table}"') == 0, (
        "an absent context returned rows"
    )


@pytest.mark.asyncio
async def test_writable_tenant_tables_enforce_write_side_rls(admin_conn, runtime_conn):
    role = await runtime_conn.fetchval("SELECT current_user")
    writable = set(await _writable_tables(admin_conn, role))
    tenant_tables = set(await _tenant_tables(admin_conn))
    targets = sorted(writable & tenant_tables)
    assert targets, "no writable tenant tables found; check the migration grants"

    failures: list[str] = []
    for table in targets:
        try:
            await _check_writable_table(admin_conn, runtime_conn, table)
        except AssertionError as exc:
            failures.append(f"{table}: {exc}")
    assert not failures, "write-side RLS gaps:\n" + "\n".join(failures)


# Read-only by design (owner-visible allow-list, R14-B rule): a denial
# assertion is only legitimate for tables on this list, each with its reason.
# Everything else tenant-owned must be writable by the runtime role — the
# previous version of this test instead asserted that *any* non-writable
# tenant table denies INSERT, which quietly encoded the N19 breakage
# (messages could not be posted at all) as expected behaviour.
READ_ONLY_BY_DESIGN: dict[str, str] = {
    # Global definitions: the app reads role names; the permission *matrix*
    # lives in app/core/permissions.py. No app code writes these tables.
    "roles": (
        "read-only by design: global role definitions, "
        "seeded by migrations/fixtures; app never writes"
    ),
    "permissions": (
        "read-only by design: global permission definitions, "
        "seeded by migrations/fixtures; app never writes"
    ),
    "permission_roles": (
        "read-only by design: association seeded by migrations/fixtures; "
        "app neither reads nor writes it"
    ),
    # Provisioned by operators (SQL/migrations), read by the app for tenant
    # resolution (see N13 for the separate read-exposure decision).
    "tenants": (
        "read-only by design: tenant provisioning is operator/migration work; "
        "the app only resolves tenants"
    ),
    # Migration bookkeeping only; never an app data path.
    "alembic_version": (
        "read-only by design: migration bookkeeping, written only by Alembic as the owner"
    ),
    "checkpoint_migrations": "read-only by design: LangGraph migration bookkeeping, owner/DDL only",
}


@pytest.mark.asyncio
async def test_non_writable_tenant_tables_deny_insert(admin_conn, runtime_conn):
    role = await runtime_conn.fetchval("SELECT current_user")
    writable = set(await _writable_tables(admin_conn, role))
    tenant_tables = await _tenant_tables(admin_conn)
    read_only = sorted(set(tenant_tables) - writable)

    unexpected = [t for t in read_only if t not in READ_ONLY_BY_DESIGN]
    assert not unexpected, (
        "tenant tables are not writable by the runtime role and are not on "
        f"the read-only-by-design allow-list: {unexpected}. Grant the writes "
        "the app performs (with a migration + test) or add a reasoned "
        "allow-list entry above — do not just accept the denial."
    )

    failures: list[str] = []
    for table in read_only:
        sql, params = await _build_insert(admin_conn, table, uuid.uuid4())
        await _set_context(runtime_conn, uuid.uuid4())
        try:
            await runtime_conn.execute(sql, *params)
        except asyncpg.exceptions.InsufficientPrivilegeError:
            continue
        else:
            failures.append(table)
    assert not failures, "runtime role could INSERT into: " + ", ".join(failures)

    # The global read-only allow-list tables must also deny INSERT. Minimal
    # hand-built rows (these tables have no tenant_id to build generically).
    global_probes = {
        "tenants": (
            "INSERT INTO tenants(id,name) VALUES($1,$2)",
            (uuid.uuid4(), "probe-tenant"),
        ),
        "roles": ("INSERT INTO roles(id,name) VALUES($1,$2)", (uuid.uuid4(), "probe-role")),
        "permissions": (
            "INSERT INTO permissions(id,name,resource) VALUES($1,$2,$3)",
            (uuid.uuid4(), "probe:perm", "probe"),
        ),
        "permission_roles": (
            "INSERT INTO permission_roles(permission_id,role_id) VALUES($1,$2)",
            (uuid.uuid4(), uuid.uuid4()),
        ),
        "alembic_version": (
            "INSERT INTO alembic_version(version_num) VALUES($1)",
            ("probe0000000",),
        ),
        "checkpoint_migrations": ("INSERT INTO checkpoint_migrations(v) VALUES($1)", (999999,)),
    }
    for table, (sql, params) in global_probes.items():
        assert table in READ_ONLY_BY_DESIGN, f"{table} missing its allow-list reason"
        await _set_context(runtime_conn, uuid.uuid4())
        try:
            await runtime_conn.execute(sql, *params)
        except asyncpg.exceptions.InsufficientPrivilegeError:
            continue
        failures.append(f"{table} (global read-only allow-list)")
    assert not failures, "runtime role could INSERT into allow-listed tables: " + ", ".join(
        failures
    )


# --- Checkpoint tables (thread_id prefix policy) --------------------------


async def _seed_checkpoint(admin, table: str, thread_id: str) -> None:
    if table == "checkpoints":
        await admin.execute(
            "INSERT INTO checkpoints(thread_id, checkpoint_ns, checkpoint_id, type, "
            "checkpoint, metadata) VALUES($1, '', $2, 'json', '{}'::jsonb, '{}'::jsonb)",
            thread_id,
            str(uuid.uuid4()),
        )
    elif table == "checkpoint_writes":
        await admin.execute(
            "INSERT INTO checkpoint_writes(thread_id, checkpoint_ns, checkpoint_id, "
            "task_id, idx, channel, blob) VALUES($1, '', $2, $3, 0, 'c', $4)",
            thread_id,
            str(uuid.uuid4()),
            str(uuid.uuid4()),
            b"",
        )
    else:  # checkpoint_blobs
        await admin.execute(
            "INSERT INTO checkpoint_blobs(thread_id, checkpoint_ns, channel, version, type, blob) "
            "VALUES($1, '', 'c', $2, 'empty', NULL)",
            thread_id,
            str(uuid.uuid4()),
        )


@pytest.mark.asyncio
async def test_checkpoint_tables_enforce_thread_prefix_rls(admin_conn, runtime_conn):
    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    failures: list[str] = []
    for table in ("checkpoints", "checkpoint_writes", "checkpoint_blobs"):
        thread_b = f"agent-{tenant_b}-{uuid.uuid4()}-t0"
        await admin_conn.execute("SET session_replication_role = replica")
        try:
            await _seed_checkpoint(admin_conn, table, thread_b)
        finally:
            await admin_conn.execute("SET session_replication_role = origin")

        await _set_context(runtime_conn, tenant_a)
        count = await runtime_conn.fetchval(
            f'SELECT count(*) FROM "{table}" WHERE thread_id = $1', thread_b
        )
        if count != 0:
            failures.append(f"{table}: cross-tenant read returned rows")
        updated = await runtime_conn.execute(
            f'UPDATE "{table}" SET thread_id = thread_id WHERE thread_id = $1', thread_b
        )
        if not updated.endswith(" 0"):
            failures.append(f"{table}: cross-tenant UPDATE affected rows ({updated})")
        deleted = await runtime_conn.execute(
            f'DELETE FROM "{table}" WHERE thread_id = $1', thread_b
        )
        if not deleted.endswith(" 0"):
            failures.append(f"{table}: cross-tenant DELETE affected rows ({deleted})")

        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            await _seed_checkpoint(runtime_conn, table, f"agent-{tenant_b}-{uuid.uuid4()}-t2")

    assert not failures, "checkpoint write-side RLS gaps:\n" + "\n".join(failures)


# --- messages / user_roles write side (R14-B, N19) -------------------------
# These tables have no tenant_id column; isolation is by parent-scoped
# policy (conversation / user, plus sender / assigner checks from the
# c14b00000001 migration). Own-tenant writes MUST succeed — that is the
# regression R14 measured (HTTP 500 on post-message before the grants).


@pytest_asyncio.fixture
async def conversation_graph(admin_engine, identity):
    """Seed a valid two-tenant FK graph via the owner ORM session.

    Every parent entity exists in both tenants with real FK wiring, so the
    catalog FK test below can copy a *valid* tenant-A child row and change
    exactly one parent reference at a time.
    """
    from sqlalchemy import select as sa_select

    from app.models import (
        Approval,
        AuditEvent,
        Conversation,
        Customer,
        Document,
        DocumentChunk,
        Interaction,
        Message,
        RefreshToken,
        ResumeDispatch,
        Role,
        SupportCase,
        User,
        UserRole,
        VoiceAudioArtifact,
        VoiceConnectionTicket,
        VoiceSession,
    )
    from app.models.consent_record import ConsentRecord

    factory = sessionmaker(admin_engine, class_=AsyncSession, expire_on_commit=False)
    ta, tb = identity["tenant_a"], identity["tenant_b"]
    ua = identity["user_id"]
    async with factory() as s:
        role = (await s.execute(sa_select(Role).where(Role.name == "agent"))).scalar_one_or_none()
        if role is None:
            role = Role(name="agent", description="probe role", is_system_role=True, is_active=True)
            s.add(role)
            await s.flush()
        user_b = User(
            id=uuid.uuid4(),
            tenant_id=tb,
            email=f"r13g-b-{uuid.uuid4().hex[:8]}@example.test",
            password_hash="x",
            full_name="User B",
            is_active=True,
            is_verified=True,
        )
        s.add(user_b)
        await s.flush()
        s.add(UserRole(user_id=user_b.id, role_id=role.id, is_active=True))
        await s.flush()

        cust_a = Customer(id=uuid.uuid4(), tenant_id=ta, name="Cust A")
        cust_b = Customer(id=uuid.uuid4(), tenant_id=tb, name="Cust B")
        s.add_all([cust_a, cust_b])
        await s.flush()

        conv_a = Conversation(
            id=uuid.uuid4(), tenant_id=ta, customer_id=cust_a.id, agent_id=ua, channel="chat"
        )
        conv_b = Conversation(
            id=uuid.uuid4(), tenant_id=tb, customer_id=cust_b.id, agent_id=user_b.id, channel="chat"
        )
        s.add_all([conv_a, conv_b])
        await s.flush()

        msg_a = Message(
            id=uuid.uuid4(),
            conversation_id=conv_a.id,
            sender_id=ua,
            sender_type="customer",
            content="graph a",
        )
        msg_b = Message(
            id=uuid.uuid4(),
            conversation_id=conv_b.id,
            sender_id=user_b.id,
            sender_type="customer",
            content="graph b",
        )
        s.add_all([msg_a, msg_b])
        await s.flush()

        doc_a = Document(
            id=uuid.uuid4(), tenant_id=ta, title="Doc A", content="doc a", created_by=ua
        )
        doc_b = Document(
            id=uuid.uuid4(), tenant_id=tb, title="Doc B", content="doc b", created_by=user_b.id
        )
        s.add_all([doc_a, doc_b])
        await s.flush()
        chunk_a = DocumentChunk(
            id=uuid.uuid4(), document_id=doc_a.id, tenant_id=ta, text="chunk a", chunk_index=0
        )
        s.add(chunk_a)
        await s.flush()

        appr_a = Approval(
            id=uuid.uuid4(),
            tenant_id=ta,
            requester_id=ua,
            action_type="tool_use",
            action_description="probe a",
        )
        appr_b = Approval(
            id=uuid.uuid4(),
            tenant_id=tb,
            requester_id=user_b.id,
            action_type="tool_use",
            action_description="probe b",
        )
        s.add_all([appr_a, appr_b])
        await s.flush()

        inter_a = Interaction(
            id=uuid.uuid4(),
            tenant_id=ta,
            agent_id=ua,
            tool_name="toolx",
            approval_id=appr_a.id,
            conversation_id=conv_a.id,
            message_id=msg_a.id,
        )
        inter_b = Interaction(
            id=uuid.uuid4(),
            tenant_id=tb,
            agent_id=user_b.id,
            tool_name="toolx",
            approval_id=appr_b.id,
            conversation_id=conv_b.id,
            message_id=msg_b.id,
        )
        s.add_all([inter_a, inter_b])
        await s.flush()

        case_a = SupportCase(
            id=uuid.uuid4(),
            tenant_id=ta,
            customer_id=cust_a.id,
            conversation_id=conv_a.id,
            case_number=f"CASE-G-{uuid.uuid4().hex[:6]}",
            subject="s",
            description="d",
            created_by=ua,
        )
        s.add(case_a)
        await s.flush()

        consent_a = ConsentRecord(
            id=uuid.uuid4(), tenant_id=ta, customer_id=cust_a.id, purpose="pilot"
        )
        s.add(consent_a)
        await s.flush()

        vs_a = VoiceSession(
            id=uuid.uuid4(),
            tenant_id=ta,
            conversation_id=conv_a.id,
            actor_id=ua,
            turn_id=uuid.uuid4(),
            generation_id=uuid.uuid4(),
        )
        vs_b = VoiceSession(
            id=uuid.uuid4(),
            tenant_id=tb,
            conversation_id=conv_b.id,
            actor_id=user_b.id,
            turn_id=uuid.uuid4(),
            generation_id=uuid.uuid4(),
        )
        s.add_all([vs_a, vs_b])
        await s.flush()

        s.add_all(
            [
                AuditEvent(
                    id=uuid.uuid4(),
                    tenant_id=ta,
                    actor_id=ua,
                    actor_type="user",
                    action="act",
                    resource_type="r",
                    description="audit a",
                    category="auth",
                    conversation_id=conv_a.id,
                ),
                AuditEvent(
                    id=uuid.uuid4(),
                    tenant_id=tb,
                    actor_id=user_b.id,
                    actor_type="user",
                    action="act",
                    resource_type="r",
                    description="audit b",
                    category="auth",
                    conversation_id=conv_b.id,
                ),
            ]
        )
        await s.flush()

        s.add(
            RefreshToken(
                id=uuid.uuid4(),
                user_id=ua,
                tenant_id=ta,
                jti=f"graph-jti-{uuid.uuid4().hex[:12]}",
                expires_at=dt.datetime.now(dt.UTC) + dt.timedelta(days=7),
            )
        )
        s.add(
            ResumeDispatch(
                id=uuid.uuid4(),
                tenant_id=ta,
                approval_id=appr_a.id,
                conversation_id=conv_a.id,
                turn_index=0,
                execution_thread=f"agent-{ta}-graph",
                idempotency_key=f"graph-idem-{uuid.uuid4().hex[:12]}",
            )
        )
        s.add(
            VoiceConnectionTicket(
                id=uuid.uuid4(),
                token_hash=f"graph-hash-{uuid.uuid4().hex[:16]}",
                tenant_id=ta,
                actor_id=ua,
                voice_session_id=vs_a.id,
                conversation_id=conv_a.id,
                expires_at=dt.datetime.now(dt.UTC) + dt.timedelta(hours=1),
            )
        )
        s.add(
            VoiceAudioArtifact(
                id=uuid.uuid4(),
                tenant_id=ta,
                session_id=vs_a.id,
                storage_key=f"graph-{uuid.uuid4().hex[:12]}.wav",
            )
        )
        await s.commit()
        return {
            "tenant_a": ta,
            "tenant_b": tb,
            "user_a": ua,
            "user_b": user_b.id,
            "role_id": role.id,
            "cust_a": cust_a.id,
            "cust_b": cust_b.id,
            "conv_a": conv_a.id,
            "conv_b": conv_b.id,
            "msg_a": msg_a.id,
            "msg_b": msg_b.id,
            "doc_a": doc_a.id,
            "doc_b": doc_b.id,
            "approval_a": appr_a.id,
            "approval_b": appr_b.id,
            "interaction_a": inter_a.id,
            "interaction_b": inter_b.id,
            "case_a": case_a.id,
            "consent_a": consent_a.id,
            "session_a": vs_a.id,
            "session_b": vs_b.id,
        }


@pytest.mark.asyncio
async def test_messages_write_side_scoped_by_conversation_and_sender(
    admin_conn, runtime_conn, identity, conversation_graph
):
    g = conversation_graph
    # Own-tenant write must succeed (the N19 regression: it used to 500).
    await _set_context(runtime_conn, g["tenant_a"])
    msg_a = uuid.uuid4()
    await runtime_conn.execute(
        "INSERT INTO messages(id,conversation_id,sender_id,sender_type,content,"
        "content_type,language,is_transcribed,ai_used,channel,metadata,tags,timestamp) "
        "VALUES($1,$2,$3,'customer','own','text','ar',false,false,'chat','{}'::json,'[]'::json,now())",
        msg_a,
        g["conv_a"],
        g["user_a"],
    )
    # Other tenant's conversation: WITH CHECK denial.
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        await runtime_conn.execute(
            "INSERT INTO messages(id,conversation_id,sender_id,sender_type,content) "
            "VALUES($1,$2,$3,'customer','foreign')",
            uuid.uuid4(),
            g["conv_b"],
            g["user_b"],
        )
    # Own conversation but other tenant's sender: sender check denial.
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        await runtime_conn.execute(
            "INSERT INTO messages(id,conversation_id,sender_id,sender_type,content) "
            "VALUES($1,$2,$3,'customer','foreign-sender')",
            uuid.uuid4(),
            g["conv_a"],
            g["user_b"],
        )
    # Update own message works; moving it to tenant B's conversation fails.
    await runtime_conn.execute("UPDATE messages SET content='own-edited' WHERE id=$1", msg_a)
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        await runtime_conn.execute(
            "UPDATE messages SET conversation_id=$1 WHERE id=$2", g["conv_b"], msg_a
        )
    # Foreign message (seeded as owner) is invisible/untouchable under A.
    msg_b = uuid.uuid4()
    await admin_conn.execute("SET session_replication_role = replica")
    try:
        await admin_conn.execute(
            "INSERT INTO messages(id,conversation_id,sender_id,sender_type,content,"
            "content_type,language,is_transcribed,ai_used,channel,metadata,tags,timestamp) "
            "VALUES($1,$2,$3,'customer','b-msg','text','ar',false,false,'chat','{}'::json,'[]'::json,now())",
            msg_b,
            g["conv_b"],
            g["user_b"],
        )
    finally:
        await admin_conn.execute("SET session_replication_role = origin")
    assert await runtime_conn.fetchval("SELECT count(*) FROM messages WHERE id=$1", msg_b) == 0
    deleted = await runtime_conn.execute("DELETE FROM messages WHERE id=$1", msg_b)
    assert deleted.endswith(" 0"), f"cross-tenant DELETE affected rows ({deleted})"


@pytest.mark.asyncio
async def test_user_roles_write_side_scoped_by_user_and_assigner(
    admin_conn, runtime_conn, identity, conversation_graph
):
    g = conversation_graph
    await _set_context(runtime_conn, g["tenant_a"])
    # Own-tenant assignment must succeed.
    await runtime_conn.execute(
        "INSERT INTO user_roles(user_id,role_id,assigned_by,is_active,assigned_at) "
        "VALUES($1,$2,$3,true,now())",
        g["user_a"],
        g["role_id"],
        g["user_a"],
    )
    # Tenant B's user: policy denial.
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        await runtime_conn.execute(
            "INSERT INTO user_roles(user_id,role_id,is_active,assigned_at) "
            "VALUES($1,$2,true,now())",
            g["user_b"],
            g["role_id"],
        )
    # Own user but assigner from tenant B: assigner-check denial.
    other_role = await admin_conn.fetchval(
        "SELECT id FROM roles WHERE name='admin' ORDER BY created_at LIMIT 1"
    )
    if other_role is None:
        await admin_conn.execute(
            "INSERT INTO roles(id,name,description,is_system_role,is_active,hierarchy,created_at) "
            "VALUES($1,'admin','probe admin',true,true,90,now())",
            uuid.uuid4(),
        )
        other_role = await admin_conn.fetchval(
            "SELECT id FROM roles WHERE name='admin' ORDER BY created_at LIMIT 1"
        )
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        await runtime_conn.execute(
            "INSERT INTO user_roles(user_id,role_id,assigned_by,is_active,assigned_at) "
            "VALUES($1,$2,$3,true,now())",
            g["user_a"],
            other_role,
            g["user_b"],
        )
    # Cleanup own assignment so reruns in the same DB stay clean.
    await runtime_conn.execute(
        "DELETE FROM user_roles WHERE user_id=$1 AND role_id=$2", g["user_a"], g["role_id"]
    )


# --- Composite FK integrity, catalog-generated (R14-B, N18) -----------------


@pytest.mark.asyncio
async def test_composite_fk_edges_reject_cross_tenant_parents(
    admin_conn, runtime_conn, identity, conversation_graph
):
    """For every composite FK in the catalog: A-child → B-parent must fail,
    and B-parent vs nonexistent-parent must raise the SAME error (no oracle).
    """
    g = conversation_graph
    edges = await admin_conn.fetch(
        """
        SELECT conrelid::regclass::text AS child, conname,
               (SELECT string_agg(a.attname, ',' ORDER BY k.ord)
                  FROM unnest(conkey) WITH ORDINALITY AS k(attnum, ord)
                  JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
                 WHERE c.conkey[1] = k.attnum AND k.ord = 2) AS parent_col,
               confrelid::regclass::text AS parent
        FROM pg_constraint c
        WHERE c.contype = 'f'
          AND pg_get_constraintdef(c.oid) LIKE 'FOREIGN KEY (tenant_id, %'
        ORDER BY child, conname
        """
    )
    assert edges, "no composite tenant FKs found; check the c14b00000002 migration"

    # One valid tenant-A child row per child table, from the seeded graph
    # (conversation_graph wires every FK to tenant-A parents), plus the
    # tenant-B counterpart id per parent table from the same graph.
    seeded: dict[str, dict] = {}
    for edge in edges:
        child = edge["child"].strip('"')
        if child not in seeded:
            row = await admin_conn.fetchrow(
                f'SELECT * FROM "{child}" WHERE tenant_id=$1 LIMIT 1', g["tenant_a"]
            )
            assert row is not None, f"could not seed a tenant-A row in {child}"
            seeded[child] = dict(row)

    parent_b: dict[str, object] = {
        "users": g["user_b"],
        "customers": g["cust_b"],
        "conversations": g["conv_b"],
        "documents": g["doc_b"],
        "approvals": g["approval_b"],
        "interactions": g["interaction_b"],
        "voice_sessions": g["session_b"],
    }

    await _set_context(runtime_conn, g["tenant_a"])
    failures: list[str] = []
    for edge in edges:
        child = edge["child"].strip('"')
        parent = edge["parent"].strip('"')
        parent_col = edge["parent_col"]
        if not parent_col or parent_col == "tenant_id":
            continue
        base = dict(seeded[child])
        if "id" not in base:
            continue
        errors: dict[str, str] = {}
        for label, bad_parent in (("B", parent_b[parent]), ("nonexistent", uuid.uuid4())):
            row = dict(base)
            row["id"] = uuid.uuid4()
            row[parent_col] = bad_parent
            cols = list(row.keys())
            placeholders = ", ".join(f"${i + 1}" for i in range(len(cols)))
            try:
                await runtime_conn.execute(
                    f'INSERT INTO "{child}" ({", ".join(cols)}) VALUES ({placeholders})',
                    *[row[c] for c in cols],
                )
                failures.append(f"{child}.{parent_col}: {label} parent was ACCEPTED")
                errors[label] = ""
            except Exception as exc:  # noqa: BLE001 — compared below
                errors[label] = (
                    f"{type(exc).__name__}:{getattr(exc, 'sqlstate', '')}:"
                    + str(exc).splitlines()[0]
                )
        if errors.get("B") and errors.get("nonexistent") and errors["B"] != errors["nonexistent"]:
            failures.append(
                f"{child}.{parent_col}: B-parent error differs from nonexistent-parent error "
                f"(existence oracle): B={errors['B']!r} nonexistent={errors['nonexistent']!r}"
            )
    assert not failures, "composite FK gaps:\n" + "\n".join(failures)

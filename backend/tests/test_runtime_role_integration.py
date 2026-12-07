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

    updated = await runtime.execute(
        f'UPDATE "{table}" SET tenant_id = tenant_id WHERE tenant_id = $1', str(tenant_b)
    )
    assert updated.endswith(" 0"), f"cross-tenant UPDATE affected rows ({updated})"

    deleted = await runtime.execute(f'DELETE FROM "{table}" WHERE tenant_id = $1', str(tenant_b))
    assert deleted.endswith(" 0"), f"cross-tenant DELETE affected rows ({deleted})"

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


@pytest.mark.asyncio
async def test_non_writable_tenant_tables_deny_insert(admin_conn, runtime_conn):
    role = await runtime_conn.fetchval("SELECT current_user")
    writable = set(await _writable_tables(admin_conn, role))
    tenant_tables = await _tenant_tables(admin_conn)
    read_only = sorted(set(tenant_tables) - writable)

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

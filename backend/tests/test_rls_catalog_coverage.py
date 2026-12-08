"""R13-A: catalog-driven RLS coverage for the runtime role.

N9 was a direct SELECT on ``messages`` returning every tenant's rows. A hand
list of tables would have missed it, so this test asks PostgreSQL which tables
``helix_runtime`` can reach and requires each one to be either protected by
RLS + FORCE RLS, or allow-listed here with a written reason.

A new table with a grant fails this test until someone protects it or explains
why it is global.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

DATABASE_URL = os.environ.get("DATABASE_URL", "")
POSTGRES = DATABASE_URL.startswith("postgresql")

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL RLS only")

RUNTIME_ROLE = "helix_runtime"

# Tables the runtime role may read that hold no tenant-scoped data, or that are
# the tenancy root needed before a tenant context exists. Each needs a reason.
ALLOW_LIST: dict[str, str] = {
    "tenants": (
        "tenancy root: authentication resolves a tenant by domain before any "
        "token exists (app/services/authentication.py:resolve_tenant), so it "
        "cannot be scoped to app.current_tenant_id() without breaking login. "
        "It exposes tenant directory metadata only, not tenant content."
    ),
    "embedding_models": "global model catalogue, shared by every tenant",
    "permissions": "system-wide permission definitions",
    "roles": "system-wide role definitions",
    "retention_runs": (
        "global retention worker run log: no tenant_id, aggregate counters "
        "only; written by the worker, not by tenant requests"
    ),
    "checkpoint_migrations": "LangGraph schema-version marker; no tenant data",
}


@pytest_asyncio.fixture(scope="module")
async def engine():
    eng = create_async_engine(DATABASE_URL)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture(scope="module")
async def owner_engine():
    """Owner engine for seeding (DDL/range writes the runtime role must not
    have — e.g. INSERT INTO tenants). Falls back to DATABASE_URL when no
    separate owner URL is configured (the superuser suite)."""
    url = os.environ.get("TEST_DATABASE_URL") or DATABASE_URL
    eng = create_async_engine(url)
    yield eng
    await eng.dispose()


def _token(secret: bytes, tenant_id: str) -> str:
    return hmac.new(secret, tenant_id.encode(), hashlib.sha256).hexdigest()


@pytest.mark.asyncio
async def test_every_privileged_table_is_protected_or_allow_listed(engine):
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT n.nspname || '.' || c.relname AS name,
                           c.relrowsecurity AS rls,
                           c.relforcerowsecurity AS force,
                           (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE c.relkind = 'r'
                      AND n.nspname IN ('public', 'app')
                      AND has_table_privilege(
                          :role, c.oid, 'SELECT,INSERT,UPDATE,DELETE')
                    ORDER BY 1
                    """
                ),
                {"role": RUNTIME_ROLE},
            )
        ).all()

    assert rows, "catalog returned no tables: is the migration applied?"
    unprotected = []
    for name, rls, force, policies in rows:
        short = name.split(".", 1)[1]
        if short in ALLOW_LIST:
            continue
        if not (rls and force and policies > 0):
            unprotected.append(f"{name} (rls={rls}, force={force}, policies={policies})")
    assert not unprotected, (
        "runtime-reachable tables without RLS+FORCE+policy (add a policy or an "
        f"ALLOW_LIST reason): {unprotected}"
    )


async def _seed_two_tenants(conn) -> tuple[str, str, str, str]:
    """Insert 2 tenants, 2 conversations, 3+2 messages. Returns ids and token."""
    ta, tb = uuid.uuid4(), uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO tenants (id,name,settings,is_active,created_at,updated_at) "
            "VALUES (:a,'r13a-a','{}'::json,true,now(),now()), "
            "(:b,'r13a-b','{}'::json,true,now(),now())"
        ),
        {"a": ta, "b": tb},
    )
    ca, cb = uuid.uuid4(), uuid.uuid4()
    for cid, tid in ((ca, ta), (cb, tb)):
        await conn.execute(
            text(
                "INSERT INTO conversations (id,tenant_id,channel,language,started_at,"
                "context,status,tags,priority,created_at,updated_at) VALUES "
                "(:id,:t,'chat','ar',now(),'{}'::json,'open','[]'::json,'normal',now(),now())"
            ),
            {"id": cid, "t": tid},
        )
    for cid, n, label in ((ca, 3, "A"), (cb, 2, "B")):
        for i in range(n):
            await conn.execute(
                text(
                    "INSERT INTO messages (id,conversation_id,sender_type,content,"
                    "content_type,language,timestamp,is_transcribed,ai_used,channel,"
                    "metadata,tags) VALUES (:id,:c,'customer',:content,'text','ar',"
                    "now(),false,false,'chat','{}'::json,'[]'::json)"
                ),
                {"id": uuid.uuid4(), "c": cid, "content": f"{label}-{i}"},
            )
    secret = (
        await conn.execute(text("SELECT secret FROM app.tenant_auth_secret WHERE id=1"))
    ).scalar_one()
    return str(ta), str(tb), str(ca), _token(bytes(secret), str(ta))


@pytest.mark.asyncio
async def test_messages_tenant_isolation(engine, owner_engine):
    """N9 regression: messages must fail closed and filter to the tenant."""
    async with owner_engine.begin() as conn:
        ta, _tb, _ca, tok = await _seed_two_tenants(conn)
    async with engine.begin() as conn:

        async def count(tid, token):
            await conn.execute(text("SET LOCAL ROLE helix_runtime"))
            await conn.execute(text("SELECT set_config('app.tenant_id',:t,true)"), {"t": tid or ""})
            await conn.execute(
                text("SELECT set_config('app.tenant_token',:t,true)"), {"t": token or ""}
            )
            n = (await conn.execute(text("SELECT count(*) FROM messages"))).scalar_one()
            await conn.execute(text("RESET ROLE"))
            return n

        assert await count(None, None) == 0, "no tenant context must see no messages"
        assert await count(ta, "deadbeef" * 8) == 0, "forged token must see no messages"
        assert await count(ta, tok) == 3, "tenant A must see only its 3 messages"

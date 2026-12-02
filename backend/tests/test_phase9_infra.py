"""Phase 9 production-like infrastructure qualification (real PG + Redis).

Requires TEST_POSTGRES_DATABASE_URL (isolated PG with migrations applied) and
 optionally REDIS_URL_TEST (real Redis). Tests skip when absent.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import Base, get_session
from app.main import app

PG_URL = os.environ.get("TEST_POSTGRES_DATABASE_URL", "")
REDIS_URL = os.environ.get("REDIS_URL_TEST", "")
BACKEND_DIR = Path(__file__).resolve().parents[1]


def _expected_alembic_head() -> str:
    """Single scripted head; keeps this check in step with new migrations."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini"))).get_heads()
    assert len(heads) == 1, heads
    return heads[0]


@pytest.mark.asyncio
async def test_pg_migrations_rls_and_verifier():
    if not PG_URL.startswith("postgresql"):
        pytest.skip("isolated PostgreSQL not configured")
    import asyncpg

    dsn = PG_URL.replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = await asyncpg.connect(dsn, timeout=5)
    try:
        head = await conn.fetchval("SELECT version_num FROM alembic_version")
        assert head == _expected_alembic_head(), head
        for table in (
            "checkpoints",
            "resume_dispatches",
            "voice_sessions",
            "voice_connection_tickets",
            "approvals",
        ):
            row = await conn.fetchrow(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname=$1", table
            )
            assert row and row["relrowsecurity"] and row["relforcerowsecurity"], table
        fn = await conn.fetchrow(
            """SELECT p.prosecdef, pg_get_userbyid(p.proowner) AS owner
               FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
               WHERE n.nspname='app' AND p.proname='current_tenant_id'"""
        )
        assert fn and fn["prosecdef"] and fn["owner"] == "postgres"
        roles = await conn.fetch(
            "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname LIKE 'helix%'"
        )
        assert any(not r["rolsuper"] and not r["rolbypassrls"] for r in roles)
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_pg_transaction_integrity_and_reconnect():
    if not PG_URL.startswith("postgresql"):
        pytest.skip("isolated PostgreSQL not configured")
    import asyncpg

    dsn = PG_URL.replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = await asyncpg.connect(dsn, timeout=5)
    try:
        await conn.execute("BEGIN")
        await conn.execute("SELECT 1")
        await conn.execute("ROLLBACK")
        assert await conn.fetchval("SELECT 1") == 1
        await conn.close()
        conn = await asyncpg.connect(dsn, timeout=5)  # reconnect after clean close
        assert await conn.fetchval("SELECT 2") == 2
    finally:
        await conn.close()


def test_real_redis_connectivity_and_failure_classification():
    if not REDIS_URL:
        pytest.skip("real Redis test endpoint not configured")
    import redis

    client = redis.from_url(REDIS_URL, socket_connect_timeout=2)
    assert client.ping() is True
    client.close()
    bad = redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=1)
    with pytest.raises(redis.exceptions.ConnectionError):
        bad.ping()
    bad.close()


def test_health_endpoints_against_real_pg():
    if not PG_URL.startswith("postgresql"):
        pytest.skip("isolated PostgreSQL not configured")
    engine = create_async_engine(PG_URL, pool_pre_ping=True)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    app.dependency_overrides[get_session] = override
    try:
        with TestClient(app) as client:
            r = client.get("/api/v1/health")
            assert r.status_code == 200 and r.json()["status"] == "healthy"
            r = client.get("/api/v1/health/database")
            assert r.status_code == 200 and r.json()["database"] == "connected"
            for marker in ("SECRET_KEY", "TENANT_CONTEXT_HMAC_SECRET", "postgresql://"):
                assert marker.lower() not in r.text.lower()
    finally:
        app.dependency_overrides.clear()
        import asyncio

        asyncio.run(engine.dispose())


@pytest.mark.asyncio
async def test_voice_ticket_lifecycle_on_real_pg():
    if not PG_URL.startswith("postgresql"):
        pytest.skip("isolated PostgreSQL not configured")
    from fastapi import HTTPException
    from sqlalchemy import select

    from app.core.deps import Principal
    from app.models import Conversation, Role, Tenant, User, UserRole
    from app.voice.session import create_session
    from app.voice.ticket import consume_ticket, issue_ticket

    engine = create_async_engine(PG_URL, pool_pre_ping=True)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        role = (await s.execute(select(Role).where(Role.name == "manager"))).scalar_one_or_none()
        if role is None:
            role = Role(
                name="manager", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add(role)
            await s.flush()
        t = Tenant(name="infra", domain=f"i-{uuid.uuid4().hex[:8]}.example")
        s.add(t)
        await s.flush()
        u = User(
            email=f"i-{uuid.uuid4().hex[:8]}@e.com",
            full_name="I",
            password_hash="x",
            tenant_id=t.id,
            is_active=True,
        )
        s.add(u)
        await s.flush()
        s.add(UserRole(user_id=u.id, role_id=role.id))
        conv = Conversation(tenant_id=t.id, channel="chat", language="ar")
        s.add(conv)
        await s.commit()
        await s.refresh(u)
        p = Principal(user=u, tenant_id=t.id, roles=("manager",))
        voice = await create_session(s, p, conversation_id=conv.id)
        token, _ = await issue_ticket(s, p, voice_session_id=voice.id)
        await consume_ticket(s, token, expected_tenant=t.id, expected_session=voice.id)
        with pytest.raises(HTTPException):
            await consume_ticket(s, token, expected_tenant=t.id, expected_session=voice.id)
    await engine.dispose()

"""Phase 7 cross-layer security acceptance tests."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, get_password_hash
from app.db import Base, get_session
from app.main import app
from app.models import Conversation, Role, Tenant, User, UserRole, VoiceConnectionTicket
from app.voice.ticket import _hash, consume_ticket, issue_ticket
from app.web import CSRF_COOKIE, SESSION_COOKIE


@pytest.fixture
def ctx():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def override():
            async with maker() as s:
                yield s

        app.dependency_overrides[get_session] = override
        async with maker() as s:
            r1 = Role(
                name="manager", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            r2 = Role(
                name="supervisor", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add_all([r1, r2])
            await s.flush()
            ta = Tenant(name="a", domain="a.example")
            tb = Tenant(name="b", domain="b.example")
            s.add_all([ta, tb])
            await s.flush()
            ua = User(
                email="a@e.com",
                full_name="A",
                password_hash=get_password_hash("x"),
                tenant_id=ta.id,
                is_active=True,
            )
            ub = User(
                email="b@e.com",
                full_name="B",
                password_hash=get_password_hash("x"),
                tenant_id=tb.id,
                is_active=True,
            )
            s.add_all([ua, ub])
            await s.flush()
            s.add_all(
                [UserRole(user_id=ua.id, role_id=r1.id), UserRole(user_id=ub.id, role_id=r2.id)]
            )
            ca = Conversation(tenant_id=ta.id, channel="chat", language="ar")
            cb = Conversation(tenant_id=tb.id, channel="chat", language="ar")
            s.add_all([ca, cb])
            await s.commit()
            return {"maker": maker, "ta": ta, "tb": tb, "ua": ua, "ub": ub, "ca": ca, "cb": cb}

    import asyncio

    data = asyncio.run(setup())
    with TestClient(app) as client:
        yield client, data
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def auth(client, user, roles=("manager",)):
    token = create_access_token(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_version=user.token_version,
        roles=list(roles),
    )
    client.cookies.set(SESSION_COOKIE, token)
    client.cookies.set(CSRF_COOKIE, "csrf")


# --- Tenant isolation across the browser surface --------------------------


def test_cross_tenant_conversation_detail_blocked(ctx):
    client, d = ctx
    auth(client, d["ua"])
    r = client.get(f"/workspace/conversations/{d['cb'].id}")
    assert r.status_code == 404


def test_cross_tenant_voice_session_blocked(ctx):
    client, d = ctx
    auth(client, d["ub"])
    r = client.post(
        "/voice/sessions/create",
        params={"conversation_id": str(d["ca"].id)},
        headers={"X-CSRF-Token": "csrf"},
    )
    assert r.status_code == 404


def test_csrf_on_workspace_message(ctx):
    client, d = ctx
    auth(client, d["ua"])
    r = client.post(f"/workspace/conversations/{d['ca'].id}/message", data={"content": "hi"})
    assert r.status_code == 403


def test_xss_is_escaped_in_workspace(ctx):
    client, d = ctx
    auth(client, d["ua"])
    payload = "<script>alert(1)</script>"
    r = client.post(
        f"/workspace/conversations/{d['ca'].id}/message",
        data={"content": payload},
        headers={"X-CSRF-Token": "csrf"},
    )
    assert r.status_code == 200
    assert "<script>alert(1)</script>" not in r.text
    assert "&lt;script&gt;" in r.text


def test_no_secrets_in_static_assets():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for path in list((root / "static" / "js").glob("*.js")) + list(
        (root / "templates").glob("*.html")
    ):
        body = path.read_text(encoding="utf-8")
        for marker in ("SECRET_KEY=", "postgresql://", "sk-", "BEGIN PRIVATE KEY"):
            assert marker.lower() not in body.lower(), path


# --- Voice ticket security -------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_ticket_redemption_single_winner(ctx):
    """Atomic single-use redemption requires real PostgreSQL FOR UPDATE."""
    import os

    pg_url = os.environ.get("TEST_POSTGRES_DATABASE_URL", "")
    if not pg_url.startswith("postgresql"):
        pytest.skip("PostgreSQL required for concurrent redemption")
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.core.deps import Principal
    from app.voice.session import create_session

    engine = create_async_engine(pg_url, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        role = (await s.execute(select(Role).where(Role.name == "manager"))).scalar_one_or_none()
        if role is None:
            role = Role(
                name="manager", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add(role)
            await s.flush()
        tenant = Tenant(name="pgticket", domain=f"pg-{uuid.uuid4().hex[:8]}.example")
        s.add(tenant)
        await s.flush()
        user = User(
            email=f"u-{uuid.uuid4().hex[:8]}@e.com",
            full_name="U",
            password_hash=get_password_hash("x"),
            tenant_id=tenant.id,
            is_active=True,
        )
        s.add(user)
        await s.flush()
        s.add(UserRole(user_id=user.id, role_id=role.id))
        conv = Conversation(tenant_id=tenant.id, channel="chat", language="ar")
        s.add(conv)
        await s.commit()
        await s.refresh(user)
        principal = Principal(user=user, tenant_id=tenant.id, roles=("manager",))
        voice = await create_session(s, principal, conversation_id=conv.id)
        token, _ = await issue_ticket(s, principal, voice_session_id=voice.id)

    async def attempt():
        async with maker() as s2:
            try:
                await consume_ticket(s2, token, expected_tenant=principal.tenant_id)
                return "ok"
            except Exception:
                return "rejected"

    results = await asyncio.gather(attempt(), attempt(), attempt())
    await engine.dispose()
    assert results.count("ok") == 1
    assert results.count("rejected") == 2


@pytest.mark.asyncio
async def test_ticket_hash_not_plaintext(ctx):
    d = ctx[1]
    async with d["maker"]() as s:
        from app.core.deps import Principal
        from app.voice.session import create_session

        u = await s.get(User, d["ua"].id)
        principal = Principal(user=u, tenant_id=u.tenant_id, roles=("manager",))
        voice = await create_session(s, principal, conversation_id=d["ca"].id)
        token, _ = await issue_ticket(s, principal, voice_session_id=voice.id)
        row = (await s.execute(__import__("sqlalchemy").select(VoiceConnectionTicket))).scalar_one()
        assert row.token_hash != token
        assert len(row.token_hash) == 64 and row.token_hash == _hash(token)


def test_websocket_origin_rejection_in_production(ctx, monkeypatch):
    client, d = ctx
    auth(client, d["ua"])
    from app.core.config import settings

    r = client.post(
        "/voice/sessions/create",
        params={"conversation_id": str(d["ca"].id)},
        headers={"X-CSRF-Token": "csrf"},
    )
    sid = r.json()["id"]
    ticket = client.post("/api/v1/voice/connection-ticket", json={"voice_session_id": sid}).json()[
        "ticket"
    ]
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    from starlette.testclient import WebSocketDenialResponse
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises((WebSocketDenialResponse, WebSocketDisconnect)):
        with client.websocket_connect(
            f"/api/v1/voice/sessions/{sid}/audio?ticket={ticket}",
            headers={"origin": "https://evil.example"},
        ) as ws:
            ws.receive_json()


# --- Messages tenant isolation (N9) proof --------------------------------------
# N9: messages has no tenant_id column and no RLS; tenant isolation is enforced
# exclusively through the conversation_id foreign key join.
# This test proves that: messages are isolated via conversation join, not RLS.
# The messages table is intentionally in SHARED_TABLES without RLS.
# Tenant isolation is enforced by requiring all message queries to join
# through conversations, which has tenant_id and RLS enabled.
# Any code path that accesses messages MUST first verify the conversation belongs
# to the tenant. This test proves the API layer correctly enforces this.


@pytest.mark.asyncio
async def test_messages_isolation_through_conversation_join():
    """N9: messages are isolated via conversation join, not RLS.

    The messages table is intentionally in SHARED_TABLES without RLS.
    Tenant isolation is enforced by requiring all message queries to join
    through conversations, which has tenant_id and RLS enabled.

    This test proves that:
    1. Messages can be accessed when querying through a tenant-scoped conversation
    2. Messages are NOT accessible without the conversation join (enforced at API layer)
    """
    import os

    pg_url = os.environ.get("TEST_POSTGRES_DATABASE_URL", "")
    if not pg_url.startswith("postgresql"):
        pytest.skip("PostgreSQL required for RLS isolation test")

    from sqlalchemy import select, text
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

    from app.db import Base
    from app.models import Conversation, Message, Tenant

    engine = create_async_engine(pg_url, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Clean up any existing data from previous test runs using TRUNCATE CASCADE
    async with engine.begin() as conn:
        for table in Base.metadata.tables.values():
            await conn.execute(text(f"TRUNCATE TABLE {table.name} CASCADE"))

    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    # Seed two tenants with conversations and messages
    async with maker() as s:
        tenant_a = Tenant(name=f"tenant-a-n9-{uuid.uuid4().hex[:6]}", domain=f"a-n9-{uuid.uuid4().hex[:6]}.example")
        tenant_b = Tenant(name=f"tenant-b-n9-{uuid.uuid4().hex[:6]}", domain=f"b-n9-{uuid.uuid4().hex[:6]}.example")
        s.add_all([tenant_a, tenant_b])
        await s.commit()

        conv_a = Conversation(tenant_id=tenant_a.id, channel="chat", language="ar")
        conv_b = Conversation(tenant_id=tenant_b.id, channel="chat", language="ar")
        s.add_all([conv_a, conv_b])
        await s.commit()

        msg_a1 = Message(
            conversation_id=conv_a.id,
            sender_type="agent",
            content="tenant-a message 1",
            language="ar",
        )
        msg_a2 = Message(
            conversation_id=conv_a.id,
            sender_type="customer",
            content="tenant-a message 2",
            language="ar",
        )
        msg_b1 = Message(
            conversation_id=conv_b.id,
            sender_type="agent",
            content="tenant-b message 1",
            language="ar",
        )
        msg_b2 = Message(
            conversation_id=conv_b.id,
            sender_type="customer",
            content="tenant-b message 2",
            language="ar",
        )
        s.add_all([msg_a1, msg_a2, msg_b1, msg_b2])
        await s.commit()

        conv_a_id = conv_a.id
        conv_b_id = conv_b.id
        tenant_a_id = tenant_a.id
        tenant_b_id = tenant_b.id

    # Test 1: Direct SELECT on messages WITHOUT join returns ALL rows (N9 confirmed)
    # This is why messages is a SHARED_TABLE - it has no RLS
    async with maker() as s:
        all_messages = (await s.execute(select(Message))).scalars().all()
        assert len(all_messages) == 4, (
            f"Direct SELECT on messages returns all rows (N9 confirmed), expected 4, got {len(all_messages)}"
        )

    # Test 2: Tenant A can read tenant A's messages through conversation join
    async with maker() as s:
        result = await s.execute(
            select(Message)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(Conversation.tenant_id == tenant_a_id)
        )
        messages = result.scalars().all()
        assert len(messages) == 2, (
            f"Tenant A should see 2 messages from its conversation, saw {len(messages)}"
        )

    # Test 3: API layer isolation - get_conversation validates tenant first
    # When tenant A tries to access tenant B's conversation, returns None
    from app.services.conversations import get_conversation

    async with maker() as s:
        conv = await get_conversation(s, tenant_id=tenant_a_id, conversation_id=conv_b_id)
        assert conv is None, (
            "API should return None for foreign conversation (tenant isolation via join proved)"
        )

    await engine.dispose()


def test_messages_isolation_blocked_by_api():
    """N9: list_messages endpoint blocks access to foreign tenant's messages.

    This proves that even though messages has no RLS, the API layer prevents
    cross-tenant access by validating conversation ownership before returning
    messages through the conversation join.
    """
    import os

    pg_url = os.environ.get("TEST_POSTGRES_DATABASE_URL", "")
    if not pg_url.startswith("postgresql"):
        pytest.skip("PostgreSQL required for API isolation test")

    from app.models import Conversation, Role, Tenant, User, UserRole

    # Use the existing ctx fixture pattern but with PostgreSQL
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.core.security import get_password_hash
    from app.db import Base, get_session
    from app.main import app

    engine = create_async_engine(
        pg_url,
        pool_pre_ping=True,
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def override():
            async with maker() as s:
                yield s

        app.dependency_overrides[get_session] = override

        async with maker() as s:
            r1 = Role(name=f"manager-{uuid.uuid4().hex[:6]}", description="", is_system_role=True, hierarchy=0, is_active=True)
            s.add(r1)
            await s.flush()

            ta = Tenant(name=f"api-a-{uuid.uuid4().hex[:6]}", domain=f"a-{uuid.uuid4().hex[:6]}.example")
            tb = Tenant(name=f"api-b-{uuid.uuid4().hex[:6]}", domain=f"b-{uuid.uuid4().hex[:6]}.example")
            s.add_all([ta, tb])
            await s.flush()

            ua = User(
                email=f"ua-{uuid.uuid4().hex[:6]}@example.com",
                full_name="A",
                password_hash=get_password_hash("x"),
                tenant_id=ta.id,
                is_active=True,
            )
            ub = User(
                email=f"ub-{uuid.uuid4().hex[:6]}@example.com",
                full_name="B",
                password_hash=get_password_hash("x"),
                tenant_id=tb.id,
                is_active=True,
            )
            s.add_all([ua, ub])
            await s.flush()

            s.add(UserRole(user_id=ua.id, role_id=r1.id))
            s.add(UserRole(user_id=ub.id, role_id=r1.id))

            conv_a = Conversation(tenant_id=ta.id, channel="chat", language="ar")
            conv_b = Conversation(tenant_id=tb.id, channel="chat", language="ar")
            s.add_all([conv_a, conv_b])
            await s.commit()

            return {"maker": maker, "ta": ta, "tb": tb, "ua": ua, "ub": ub, "conv_a": conv_a, "conv_b": conv_b}

    d = asyncio.run(setup())

    with TestClient(app) as client:
        from app.core.security import create_access_token
        from app.web import CSRF_COOKIE, SESSION_COOKIE

        # Tenant B user tries to access Tenant A's messages
        token = create_access_token(
            user_id=d["ub"].id,
            tenant_id=d["ub"].tenant_id,
            token_version=d["ub"].token_version,
            roles=["manager"],
        )
        client.cookies.set(SESSION_COOKIE, token)
        client.cookies.set(CSRF_COOKIE, "csrf")

        r = client.get(f"/workspace/conversations/{d['conv_a'].id}/messages")
        # The API should return 404 because tenant B doesn't own tenant A's conversation
        assert r.status_code == 404, (
            f"Expected 404 for foreign conversation messages, got {r.status_code}"
        )
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())

"""Phase 6 frontend integration, localization and security tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, get_password_hash
from app.db import Base, get_session
from app.i18n import dir_for, normalize_language, translate
from app.main import app
from app.models import Role, Tenant, User, UserRole
from app.web import CSRF_COOKIE, SESSION_COOKIE


@pytest.fixture
def client_and_data():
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
            admin_role = Role(
                name="admin", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            agent_role = Role(
                name="agent", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add_all([admin_role, agent_role])
            await s.flush()
            t = Tenant(name="alpha", domain="alpha.example")
            s.add(t)
            await s.flush()
            admin = User(
                email="admin@example.com",
                full_name="A",
                password_hash=get_password_hash("x"),
                tenant_id=t.id,
                is_active=True,
            )
            agent = User(
                email="agent@example.com",
                full_name="G",
                password_hash=get_password_hash("x"),
                tenant_id=t.id,
                is_active=True,
            )
            s.add_all([admin, agent])
            await s.flush()
            s.add_all(
                [
                    UserRole(user_id=admin.id, role_id=admin_role.id),
                    UserRole(user_id=agent.id, role_id=agent_role.id),
                ]
            )
            await s.commit()
            return {"maker": maker, "tenant": t, "admin": admin, "agent": agent}

    import asyncio

    data = asyncio.run(setup())
    with TestClient(app) as client:
        yield client, data
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def _auth(client, user, roles=("agent",), lang="ar"):
    token = create_access_token(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_version=user.token_version,
        roles=list(roles),
    )
    client.cookies.set(SESSION_COOKIE, token)
    client.cookies.set(CSRF_COOKIE, "test-csrf-token")
    if lang:
        client.cookies.set("helix_lang", lang)


# --- Localization ----------------------------------------------------------


def test_i18n_direction_and_translation():
    assert dir_for("ar") == "rtl"
    assert dir_for("en") == "ltr"
    assert normalize_language("fr") == "ar"
    assert translate("nav_workspace", "ar") == "مساحة الوكيل"
    assert translate("nav_workspace", "en") == "Agent Workspace"
    assert translate("nonexistent", "en") == "nonexistent"


def test_arabic_page_is_rtl(client_and_data):
    client, data = client_and_data
    _auth(client, data["agent"], lang="ar")
    r = client.get("/workspace")
    assert r.status_code == 200
    assert '<html lang="ar" dir="rtl">' in r.text
    assert "مساحة الوكيل" in r.text


def test_english_page_is_ltr(client_and_data):
    client, data = client_and_data
    _auth(client, data["agent"], roles=("agent",), lang="en")
    r = client.get("/workspace")
    assert r.status_code == 200
    assert '<html lang="en" dir="ltr">' in r.text
    assert "Agent Workspace" in r.text


# --- Auth / pages ----------------------------------------------------------


def test_pages_require_auth(client_and_data):
    client, _ = client_and_data
    for path in ("/workspace", "/approvals", "/supervisor", "/voice", "/admin"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code in {302, 303, 401}


@pytest.mark.parametrize("path", ["/workspace", "/approvals", "/supervisor", "/voice"])
def test_all_core_pages_render(client_and_data, path):
    client, data = client_and_data
    _auth(client, data["agent"])
    r = client.get(path)
    assert r.status_code == 200, r.text
    assert "helix.css" in r.text
    assert "helix.js" in r.text


def test_admin_requires_privilege(client_and_data):
    client, data = client_and_data
    _auth(client, data["agent"], roles=("agent",))
    assert client.get("/admin").status_code == 403
    _auth(client, data["admin"], roles=("admin",))
    assert client.get("/admin").status_code == 200


def test_role_nav_hides_admin(client_and_data):
    client, data = client_and_data
    _auth(client, data["agent"], roles=("agent",))
    r = client.get("/workspace")
    assert 'href="/admin"' not in r.text
    _auth(client, data["admin"], roles=("admin",))
    assert 'href="/admin"' in client.get("/workspace").text


# --- Security --------------------------------------------------------------


def test_no_secrets_in_pages(client_and_data):
    client, data = client_and_data
    _auth(client, data["admin"], roles=("admin",))
    for path in ("/workspace", "/approvals", "/supervisor", "/voice", "/admin"):
        body = client.get(path).text
        for marker in ("SECRET_KEY=", "postgresql://", "sk-", "BEGIN PRIVATE KEY"):
            assert marker.lower() not in body.lower()


def test_voice_page_shows_provider_unavailable(client_and_data):
    client, data = client_and_data
    _auth(client, data["agent"])
    body = client.get("/voice").text
    assert "configuration required" in body.lower() or "disabled" in body.lower()


def test_csrf_required_for_decision(client_and_data):
    client, data = client_and_data
    _auth(client, data["agent"])
    r = client.post(f"/approvals/{uuid.uuid4()}/decision", data={"decision": "approved"})
    assert r.status_code == 403


# --- Voice ticket lifecycle ------------------------------------------------


@pytest.mark.asyncio
async def test_voice_ticket_single_use_and_replay(client_and_data):
    from app.core.deps import Principal
    from app.models import Conversation
    from app.voice.session import create_session
    from app.voice.ticket import consume_ticket, issue_ticket

    data = client_and_data[1]
    maker = data["maker"]
    async with maker() as s:
        conv = Conversation(tenant_id=data["tenant"].id, channel="voice", language="ar")
        s.add(conv)
        await s.flush()
        user = await s.get(User, data["agent"].id)
        principal = Principal(user=user, tenant_id=user.tenant_id, roles=("agent",))
        voice = await create_session(s, principal, conversation_id=conv.id)
        token, _ = await issue_ticket(s, principal, voice_session_id=voice.id)
        redeemed = await consume_ticket(
            s, token, expected_tenant=principal.tenant_id, expected_session=voice.id
        )
        assert redeemed.voice_session_id == voice.id

        from fastapi import HTTPException

        with pytest.raises(HTTPException):
            await consume_ticket(s, token, expected_tenant=principal.tenant_id)


@pytest.mark.asyncio
async def test_voice_ticket_expired_rejected(client_and_data):
    from fastapi import HTTPException

    from app.core.deps import Principal
    from app.models import Conversation, VoiceConnectionTicket
    from app.voice.session import create_session
    from app.voice.ticket import _hash, consume_ticket

    data = client_and_data[1]
    maker = data["maker"]
    async with maker() as s:
        conv = Conversation(tenant_id=data["tenant"].id, channel="voice", language="ar")
        s.add(conv)
        await s.flush()
        user = await s.get(User, data["agent"].id)
        principal = Principal(user=user, tenant_id=user.tenant_id, roles=("agent",))
        voice = await create_session(s, principal, conversation_id=conv.id)
        ticket = VoiceConnectionTicket(
            token_hash=_hash("expired-token"),
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            voice_session_id=voice.id,
            conversation_id=conv.id,
            expires_at=datetime.now(UTC) - timedelta(seconds=5),
        )
        s.add(ticket)
        await s.commit()
        with pytest.raises(HTTPException):
            await consume_ticket(s, "expired-token")


def test_voice_websocket_ticket_handshake(client_and_data, monkeypatch):
    """Browser-compatible WS auth via short-lived single-use ticket."""
    import app.api.voice as voice_api
    from app.core.config import settings

    client, data = client_and_data
    _auth(client, data["agent"])
    with monkeypatch.context() as m:
        m.setattr(settings, "VOICE_ENABLED", True)
        r = client.post(
            "/voice/sessions/create",
            params={"conversation_id": str(uuid.uuid4())},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        # Create a conversation via the service first for a valid session.
        if r.status_code != 201:
            import asyncio

            from app.models import Conversation

            async def make_conv():
                async with data["maker"]() as s:
                    c = Conversation(tenant_id=data["tenant"].id, channel="voice", language="ar")
                    s.add(c)
                    await s.commit()
                    return c.id

            cid = asyncio.run(make_conv())
            r = client.post(
                "/voice/sessions/create",
                params={"conversation_id": str(cid)},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        assert r.status_code in {200, 201}, r.text
        sid = r.json()["id"]

        m.setattr(voice_api, "AsyncSessionLocal", data["maker"])
        m.setattr(
            voice_api,
            "build_stt_provider",
            lambda: __import__(
                "app.voice.providers", fromlist=["DisabledSTTProvider"]
            ).DisabledSTTProvider(),
        )
        m.setattr(
            voice_api,
            "build_tts_provider",
            lambda: __import__(
                "app.voice.providers", fromlist=["DisabledTTSProvider"]
            ).DisabledTTSProvider(),
        )

        ticket_res = client.post("/api/v1/voice/connection-ticket", json={"voice_session_id": sid})
        assert ticket_res.status_code == 200, ticket_res.text
        ticket = ticket_res.json()["ticket"]

        with client.websocket_connect(f"/api/v1/voice/sessions/{sid}/audio?ticket={ticket}") as ws:
            msg = ws.receive_json()
            assert msg.get("type") in {"status", "error"}

        # Replay of the same ticket must be rejected.
        with client.websocket_connect(f"/api/v1/voice/sessions/{sid}/audio?ticket={ticket}") as ws2:
            replay = ws2.receive_json()
            assert replay.get("type") == "error" and replay.get("code") == "unauthorized"

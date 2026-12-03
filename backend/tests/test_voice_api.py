"""Authenticated voice HTTP + WebSocket integration tests (P5.3/P5.9)."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.knowledge import get_embedder
from app.core.config import settings
from app.core.security import create_access_token, get_password_hash
from app.db import get_session
from app.main import app
from app.models import Conversation, Role, Tenant, User, UserRole
from tests.fakes import DeterministicEmbedder

PASSWORD = "correct-horse-battery-staple"


@pytest_asyncio.fixture
async def env():
    # A SQLite connection belongs to the event loop that opened it. This
    # fixture seeds rows in pytest's event loop while the TestClient serves
    # requests from a separate portal loop, so a shared in-memory connection
    # (StaticPool) would cross loops and raise "attached to a different loop"
    # on commit. A file-backed database with NullPool gives each loop its own
    # connection; committed rows are visible across them.
    db_fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(db_fd)
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    from app.db import Base

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    app.dependency_overrides[get_session] = override
    app.dependency_overrides[get_embedder] = lambda: DeterministicEmbedder()
    # The websocket handler uses ``app.db.AsyncSessionLocal`` directly (not
    # the get_session dependency). The lifespan also starts background tasks
    # using the same factory and the engine. Patch all for the whole fixture
    # lifetime: a per-test monkeypatch reverts before the ``client`` fixture
    # tears down, so a websocket handler still unwinding would fall back to the
    # global engine after its loop is gone. Keeping the SQLite factory active
    # until this fixture's teardown closes that race.
    import app.api.voice as voice_api
    import app.db as db_module
    import app.main as main_module

    original_voice_async_session_local = voice_api.AsyncSessionLocal
    original_db_async_session_local = db_module.AsyncSessionLocal
    original_db_engine = db_module.engine
    original_main_async_session_local = getattr(main_module, "AsyncSessionLocal", None)
    voice_api.AsyncSessionLocal = maker
    db_module.AsyncSessionLocal = maker
    db_module.engine = engine
    # Patch main module if it has its own reference
    if original_main_async_session_local is not None:
        main_module.AsyncSessionLocal = maker
    async with maker() as s:
        roles = {}
        for name in ("manager", "supervisor"):
            role = (await s.execute(select(Role).where(Role.name == name))).scalar_one_or_none()
            if role is None:
                role = Role(
                    name=name, description="", is_system_role=True, hierarchy=0, is_active=True
                )
                s.add(role)
            roles[name] = role
        await s.flush()
        tenants = []
        for name in ("alpha", "beta"):
            t = Tenant(name=name, domain=f"{name}-{uuid.uuid4().hex[:6]}.example")
            s.add(t)
            tenants.append(t)
        await s.flush()
        users = {}
        for key, t, role_name in (("a", tenants[0], "manager"), ("b", tenants[1], "manager")):
            u = User(
                email=f"{key}-{uuid.uuid4().hex[:6]}@e.com",
                full_name=key,
                password_hash=get_password_hash(PASSWORD),
                tenant_id=t.id,
                is_active=True,
            )
            s.add(u)
            await s.flush()
            s.add(UserRole(user_id=u.id, role_id=roles[role_name].id))
            users[key] = u
        conv = Conversation(tenant_id=tenants[0].id, channel="voice", language="ar")
        s.add(conv)
        await s.commit()
        await s.refresh(conv)
        data = {
            "maker": maker,
            "tenants": tenants,
            "users": users,
            "conv": conv,
        }
    with patch.object(settings, "VOICE_ENABLED", True):
        yield data
    voice_api.AsyncSessionLocal = original_voice_async_session_local
    db_module.AsyncSessionLocal = original_db_async_session_local
    db_module.engine = original_db_engine
    if original_main_async_session_local is not None:
        main_module.AsyncSessionLocal = original_main_async_session_local
    app.dependency_overrides.clear()
    await engine.dispose()
    try:
        os.unlink(db_path)
    except FileNotFoundError:
        pass


def _token(user, role="manager"):
    return create_access_token(
        user_id=user.id, tenant_id=user.tenant_id, token_version=user.token_version, roles=[role]
    )


def _headers(user):
    return {"Authorization": f"Bearer {_token(user)}"}


def _close_websocket_gracefully(ws):
    """Let the handler exit its loop and commit before the session cancels it.

    Sending ``end`` makes the endpoint transition the session to COMPLETED and
    break out of its receive loop; waiting for the server's close frame proves
    that final commit happened. Without this, Starlette's session teardown can
    cancel the handler inside a commit, leaving a shielded connection-close
    task behind on the portal loop.
    """
    ws.send_text(json.dumps({"type": "end"}))
    for _ in range(20):
        if ws.receive()["type"] == "websocket.close":
            return
    raise AssertionError("voice handler did not close after the end control")


class _FakeSTT:
    provider_id = "fake"

    async def push(self, frame):
        return []

    async def finalize(self, turn_id):
        from app.voice.providers import TranscriptionEvent

        return TranscriptionEvent(
            kind="final",
            text="ما هي سياسة الاسترجاع؟",
            turn_id=turn_id,
            provider="fake",
            language="ar",
        )

    async def cancel(self):
        return None


class _FakeTTS:
    provider_id = "fake"

    async def synthesize(self, text, *, language, voice, generation_id):
        yield b"audio-1"
        yield b"audio-2"

    async def cancel(self, generation_id):
        return None


class _EmptyTTS:
    provider_id = "empty"

    async def synthesize(self, text, *, language, voice, generation_id):
        if False:
            yield b""

    async def cancel(self, generation_id):
        return None


@pytest_asyncio.fixture
async def client(env):
    with TestClient(app) as c:
        yield c


def test_create_session_unauthenticated(client, env):
    r = client.post("/api/v1/voice/sessions", json={"conversation_id": str(env["conv"].id)})
    assert r.status_code == 401


def test_create_session_cross_tenant_conversation_rejected(client, env):
    import asyncio

    from app.models import Conversation

    async def make_foreign():
        async with env["maker"]() as s:
            c = Conversation(tenant_id=env["tenants"][1].id, channel="voice", language="ar")
            s.add(c)
            await s.commit()
            return c.id

    foreign = asyncio.run(make_foreign())
    r = client.post(
        "/api/v1/voice/sessions",
        json={"conversation_id": str(foreign)},
        headers=_headers(env["users"]["a"]),
    )
    assert r.status_code == 404


def test_create_and_get_session(client, env):
    r = client.post(
        "/api/v1/voice/sessions",
        json={"conversation_id": str(env["conv"].id), "language": "ar"},
        headers=_headers(env["users"]["a"]),
    )
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    g = client.get(f"/api/v1/voice/sessions/{sid}", headers=_headers(env["users"]["a"]))
    assert g.status_code == 200 and g.json()["status"] == "created"
    # Cross-tenant read is rejected.
    g2 = client.get(f"/api/v1/voice/sessions/{sid}", headers=_headers(env["users"]["b"]))
    assert g2.status_code == 404


def _create_session_id(env):
    import asyncio

    async def create():
        from app.core.deps import Principal
        from app.voice.session import create_session

        async with env["maker"]() as s:
            u = await s.get(User, env["users"]["a"].id)
            principal = Principal(user=u, tenant_id=u.tenant_id, roles=("manager",))
            row = await create_session(s, principal, conversation_id=env["conv"].id, language="ar")
            return row.id

    return asyncio.run(create())


def test_websocket_unauthenticated_rejected(client, env):
    sid = _create_session_id(env)
    with client.websocket_connect(f"/api/v1/voice/sessions/{sid}/audio") as ws:
        msg = ws.receive_json()
        assert msg["code"] == "unauthorized"


def test_websocket_audio_and_cancel_events(client, env, monkeypatch):
    import app.api.voice as voice_api

    sid = _create_session_id(env)
    monkeypatch.setattr(voice_api, "build_stt_provider", lambda: _FakeSTT())
    monkeypatch.setattr(voice_api, "build_tts_provider", lambda: _FakeTTS())

    with client.websocket_connect(
        f"/api/v1/voice/sessions/{sid}/audio", headers=_headers(env["users"]["a"])
    ) as ws:
        assert ws.receive_json()["type"] == "status"
        ws.send_bytes(b"\x01\x02\x03\x04")  # bounded audio frame
        ws.send_text(json.dumps({"type": "cancel"}))
        statuses = []
        for _ in range(5):
            msg = ws.receive_json()
            if msg.get("type") == "status":
                statuses.append(msg["status"])
            if "interrupted" in statuses:
                break
        assert "interrupted" in statuses
        _close_websocket_gracefully(ws)


def test_websocket_tts_failure_sends_text_fallback(client, env, monkeypatch):
    from types import SimpleNamespace

    import app.api.voice as voice_api

    sid = _create_session_id(env)
    monkeypatch.setattr(voice_api, "build_stt_provider", lambda: _FakeSTT())
    monkeypatch.setattr(voice_api, "build_tts_provider", lambda: _EmptyTTS())

    async def fake_handle_final_transcript(*args, **kwargs):
        return SimpleNamespace(
            text="نص إجابة بديل عند تعذر الصوت.", language="ar", status="completed"
        )

    monkeypatch.setattr(voice_api, "handle_final_transcript", fake_handle_final_transcript)

    with client.websocket_connect(
        f"/api/v1/voice/sessions/{sid}/audio", headers=_headers(env["users"]["a"])
    ) as ws:
        assert ws.receive_json()["type"] == "status"
        ws.send_bytes(b"\x01\x02\x03\x04")
        ws.send_text(json.dumps({"type": "finalize"}))
        ws.send_bytes(b"\x01\x02\x03\x04")
        messages = [ws.receive_json() for _ in range(3)]
        fallback = next(msg for msg in messages if msg["type"] == "text_fallback")
        assert fallback["code"] == "tts_unavailable"
        assert fallback["text"] == "نص إجابة بديل عند تعذر الصوت."
        assert fallback["message"] == "Audio unavailable; response shown as text."
        _close_websocket_gracefully(ws)


def test_oversized_audio_rejected(client, env, monkeypatch):
    import app.api.voice as voice_api

    sid = _create_session_id(env)
    monkeypatch.setattr(voice_api, "build_stt_provider", lambda: _FakeSTT())
    monkeypatch.setattr(voice_api, "build_tts_provider", lambda: _FakeTTS())
    from app.core.config import settings as s

    monkeypatch.setattr(s, "VOICE_MAX_AUDIO_BYTES", 16)

    with client.websocket_connect(
        f"/api/v1/voice/sessions/{sid}/audio", headers=_headers(env["users"]["a"])
    ) as ws:
        ws.receive_json()
        ws.send_bytes(b"x" * 64)
        msg = ws.receive_json()
        assert msg["code"] == "audio_too_large"
        _close_websocket_gracefully(ws)


def test_cross_tenant_websocket_rejected(client, env, monkeypatch):
    import app.api.voice as voice_api

    sid = _create_session_id(env)
    monkeypatch.setattr(voice_api, "build_stt_provider", lambda: _FakeSTT())
    monkeypatch.setattr(voice_api, "build_tts_provider", lambda: _FakeTTS())
    from starlette.testclient import WebSocketDenialResponse

    with pytest.raises(WebSocketDenialResponse):
        with client.websocket_connect(
            f"/api/v1/voice/sessions/{sid}/audio", headers=_headers(env["users"]["b"])
        ) as ws:
            ws.receive_json()

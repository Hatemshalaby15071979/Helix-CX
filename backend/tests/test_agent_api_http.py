"""Authenticated HTTP lifecycle tests for the agent API (P4.2.8-B).

Exercises the real FastAPI routes with real auth dependencies over ASGI HTTP,
not direct Python calls. Security checks that happen before graph execution are
tested end-to-end; the checkpointer is stubbed so no live LangGraph runtime is
required for boundary assertions.
"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.knowledge import get_embedder
from app.core.security import create_access_token, get_password_hash
from app.db import Base, get_session
from app.main import app
from app.models import Approval, Conversation, Tenant, User, UserRole
from tests.fakes import DeterministicEmbedder

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
_IS_SQLITE = TEST_DATABASE_URL.startswith("sqlite")
PASSWORD = "correct-horse-battery-staple"


@pytest_asyncio.fixture(scope="module")
async def engine_fixture():
    engine = create_async_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False} if _IS_SQLITE else {},
        **({"poolclass": StaticPool} if _IS_SQLITE else {}),
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    # Do NOT drop_all here: other modules share the session-scoped engine/tables
    # in the conftest; dropping them mid-suite causes cross-module interference.
    await engine.dispose()


@pytest_asyncio.fixture
async def db(engine_fixture):
    factory = async_sessionmaker(engine_fixture, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session


@pytest_asyncio.fixture
async def client(engine_fixture):
    factory = async_sessionmaker(engine_fixture, class_=AsyncSession, expire_on_commit=False)

    async def override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override
    app.dependency_overrides[get_embedder] = lambda: DeterministicEmbedder()
    transport = ASGITransport(app=app, client=("203.0.113.10", 12345), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def world(db):
    from app.models import Role as _Role

    roles = {}
    for name, info in _Role.ROLES.items():
        existing = (await db.execute(select(_Role).where(_Role.name == name))).scalar_one_or_none()
        if existing is None:
            existing = _Role(
                name=name,
                description=info.get("description", ""),
                is_system_role=True,
                hierarchy=info.get("hierarchy", 0),
                is_active=True,
            )
            db.add(existing)
        roles[name] = existing
    await db.flush()

    def tenant(name):
        t = Tenant(name=name, domain=f"{name}-{uuid.uuid4().hex[:8]}.example")
        db.add(t)
        return t

    ta, tb = tenant("alpha"), tenant("beta")
    await db.flush()

    def user(t, role_name, tag):
        u = User(
            tenant_id=t.id,
            email=f"{tag}-{uuid.uuid4().hex[:8]}@example.com",
            full_name=tag,
            password_hash=get_password_hash(PASSWORD),
            is_active=True,
            is_verified=True,
        )
        db.add(u)
        return u, role_name

    manager_a, r1 = user(ta, "manager", "mgr")
    agent_a, r2 = user(ta, "agent", "agent")
    manager_b, r3 = user(tb, "manager", "mgrb")
    await db.flush()
    db.add_all(
        [
            UserRole(user_id=manager_a.id, role_id=roles[r1].id),
            UserRole(user_id=agent_a.id, role_id=roles[r2].id),
            UserRole(user_id=manager_b.id, role_id=roles[r3].id),
        ]
    )
    await db.commit()
    for u in (manager_a, agent_a, manager_b):
        await db.refresh(u)
    return {"ta": ta, "tb": tb, "manager_a": manager_a, "agent_a": agent_a, "manager_b": manager_b}


def _auth(user: User, role: str) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id, tenant_id=user.tenant_id, token_version=user.token_version, roles=[role]
    )
    return {"Authorization": f"Bearer {token}"}


async def _conversation(db, tenant_id):
    c = Conversation(tenant_id=tenant_id, channel="chat", language="ar")
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return c


# --- B1: invocation --------------------------------------------------------


@pytest.mark.asyncio
async def test_unauthenticated_invocation_rejected(client):
    r = await client.post(
        "/api/v1/agents/runs", json={"conversation_id": str(uuid.uuid4()), "message": "hi"}
    )
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_cross_tenant_conversation_rejected(client, db, world):
    conv = await _conversation(db, world["ta"].id)
    # Tenant B manager must not see tenant A's conversation.
    r = await client.post(
        "/api/v1/agents/runs",
        json={"conversation_id": str(conv.id), "message": "hi"},
        headers=_auth(world["manager_b"], "manager"),
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_forged_tenant_claim_rejected(client, db, world):
    from app.core.security import create_access_token as _cat

    u = world["manager_a"]
    # Token names a different tenant than the user's row -> 401.
    token = _cat(
        user_id=u.id, tenant_id=world["tb"].id, token_version=u.token_version, roles=["manager"]
    )
    r = await client.post(
        "/api/v1/agents/runs",
        json={"conversation_id": str(uuid.uuid4()), "message": "hi"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_forged_actor_claim_rejected(client, db, world):
    from app.core.security import create_access_token as _cat

    u = world["manager_a"]
    token = _cat(
        user_id=uuid.uuid4(),
        tenant_id=u.tenant_id,
        token_version=u.token_version,
        roles=["manager"],
    )
    r = await client.post(
        "/api/v1/agents/runs",
        json={"conversation_id": str(uuid.uuid4()), "message": "hi"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_caller_checkpoint_overrides_ignored(client, db, world, monkeypatch):
    """Caller-supplied thread_id / checkpoint_ns never reach the trusted config."""
    import app.api.agents as agents_api

    captured = {}

    async def fake_compiled(ctx, session, checkpointer):
        captured["config"] = agents_api.execution_config(ctx)
        raise RuntimeError("stop before graph execution")

    monkeypatch.setattr(agents_api, "get_compiled_graph", fake_compiled)
    monkeypatch.setattr(
        agents_api, "get_checkpoint_manager", lambda: SimpleNamespace(checkpointer=None)
    )

    conv = await _conversation(db, world["ta"].id)
    await client.post(
        "/api/v1/agents/runs",
        json={
            "conversation_id": str(conv.id),
            "message": "hi",
            "thread_id": "attacker-thread",
            "checkpoint_ns": "attacker-ns",
            "tenant_id": str(world["tb"].id),
        },
        headers=_auth(world["manager_a"], "manager"),
    )
    cfg = captured["config"]["configurable"]
    assert "attacker-thread" not in cfg["thread_id"]
    assert cfg["thread_id"].startswith(f"agent-{world['ta'].id}-")
    assert cfg.get("checkpoint_ns") in (None, "")


# --- B2: status ------------------------------------------------------------


@pytest.mark.asyncio
async def test_status_cross_tenant_rejected(client, db, world):
    conv = await _conversation(db, world["ta"].id)
    r = await client.get(
        f"/api/v1/agents/runs/{conv.id}/0", headers=_auth(world["manager_b"], "manager")
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_status_unauthenticated_rejected(client):
    r = await client.get(f"/api/v1/agents/runs/{uuid.uuid4()}/0")
    assert r.status_code == 401


# --- B3: approval boundaries (before graph execution) ---------------------


async def _approval(
    db, tenant_id, requester_id, conv_id=None, thread=None, status="pending", expires_at=None
):
    a = Approval(
        tenant_id=tenant_id,
        requester_id=requester_id,
        conversation_id=conv_id,
        execution_thread=thread,
        action_type="tool_use",
        action_description="x",
        action_details={},
        tool_parameters={},
        status=status,
        priority="normal",
        expires_at=expires_at,
        is_escalated=False,
        escalation_level=0,
        review_required=True,
        can_auto_approve=False,
    )
    db.add(a)
    await db.commit()
    await db.refresh(a)
    return a


@pytest.fixture
def stub_manager(monkeypatch):
    import app.api.agents as agents_api

    monkeypatch.setattr(
        agents_api, "get_checkpoint_manager", lambda: SimpleNamespace(checkpointer=None)
    )


@pytest.mark.asyncio
async def test_resume_cross_tenant_approval_rejected(client, db, world, stub_manager):
    conv = await _conversation(db, world["ta"].id)
    approval = await _approval(db, world["tb"].id, world["manager_b"].id)
    r = await client.post(
        f"/api/v1/agents/runs/{conv.id}/0/resume",
        json={"approval_id": str(approval.id), "decision": "approved"},
        headers=_auth(world["manager_a"], "manager"),
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_resume_wrong_conversation_rejected(client, db, world, stub_manager):
    conv = await _conversation(db, world["ta"].id)
    other = await _conversation(db, world["ta"].id)
    approval = await _approval(
        db,
        world["ta"].id,
        world["agent_a"].id,
        conv_id=other.id,
        thread=f"agent-{world['ta'].id}-{other.id}-t0",
    )
    r = await client.post(
        f"/api/v1/agents/runs/{conv.id}/0/resume",
        json={"approval_id": str(approval.id), "decision": "approved"},
        headers=_auth(world["manager_a"], "manager"),
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_resume_self_approval_rejected(client, db, world, stub_manager):
    conv = await _conversation(db, world["ta"].id)
    approval = await _approval(
        db,
        world["ta"].id,
        world["manager_a"].id,
        conv_id=conv.id,
        thread=f"agent-{world['ta'].id}-{conv.id}-t0",
    )
    r = await client.post(
        f"/api/v1/agents/runs/{conv.id}/0/resume",
        json={"approval_id": str(approval.id), "decision": "approved"},
        headers=_auth(world["manager_a"], "manager"),
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_resume_expired_approval_rejected(client, db, world, stub_manager):
    from datetime import UTC, datetime, timedelta

    conv = await _conversation(db, world["ta"].id)
    approval = await _approval(
        db,
        world["ta"].id,
        world["agent_a"].id,
        conv_id=conv.id,
        thread=f"agent-{world['ta'].id}-{conv.id}-t0",
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    r = await client.post(
        f"/api/v1/agents/runs/{conv.id}/0/resume",
        json={"approval_id": str(approval.id), "decision": "approved"},
        headers=_auth(world["manager_a"], "manager"),
    )
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_decision_committed_before_graph_resume(client, db, world, monkeypatch):
    """Even if graph resume fails, the human decision is durably committed."""
    from datetime import UTC, datetime, timedelta

    import app.api.agents as agents_api

    async def fail_compiled(ctx, session, checkpointer):
        raise RuntimeError("graph resume failed")

    monkeypatch.setattr(agents_api, "get_compiled_graph", fail_compiled)
    monkeypatch.setattr(
        agents_api, "get_checkpoint_manager", lambda: SimpleNamespace(checkpointer=None)
    )

    conv = await _conversation(db, world["ta"].id)
    approval = await _approval(
        db,
        world["ta"].id,
        world["agent_a"].id,
        conv_id=conv.id,
        thread=f"agent-{world['ta'].id}-{conv.id}-t0",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    await client.post(
        f"/api/v1/agents/runs/{conv.id}/0/resume",
        json={"approval_id": str(approval.id), "decision": "approved"},
        headers=_auth(world["manager_a"], "manager"),
    )
    # The request may fail at graph resume, but the decision is persisted.
    await db.refresh(approval)
    persisted = approval
    assert persisted.status == "approved"
    assert persisted.approver_id == world["manager_a"].id

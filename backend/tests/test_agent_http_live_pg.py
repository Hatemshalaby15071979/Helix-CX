"""Live PostgreSQL checkpointer + authenticated HTTP happy path (P4.2.9-B).

Uses real FastAPI routes, real auth, real approval persistence, real
AsyncPostgresSaver and real tool-execution persistence. Only the LLM provider is
mocked. Skips unless TEST_DATABASE_URL is PostgreSQL with the P4.2.9 migrations.
"""

from __future__ import annotations

import os
import uuid
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.services.chat as chat_module
from app.agents.checkpointer import (
    close_checkpoint_manager,
    create_checkpoint_manager,
    set_checkpoint_manager,
)
from app.agents.context import AgentExecutionContext, thread_id_for
from app.agents.graph import build_agent_graph, execution_config
from app.api.knowledge import get_embedder
from app.core.deps import Principal
from app.core.security import create_access_token, get_password_hash
from app.db import Base, get_session
from app.main import app
from app.models import (
    Approval,
    Conversation,
    Interaction,
    ResumeDispatch,
    Role,
    Tenant,
    User,
    UserRole,
)
from tests.agents._helpers import make_customer
from tests.fakes import DeterministicEmbedder

URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest_asyncio.fixture
async def env():
    if not URL.startswith("postgresql"):
        pytest.skip("PostgreSQL required for live checkpointer HTTP test")
    engine = create_async_engine(URL, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    import asyncpg

    c = await asyncpg.connect(URL.replace("postgresql+asyncpg://", "postgresql://", 1), timeout=5)
    try:
        ok = await c.fetchval(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name='resume_dispatches' AND column_name='idempotency_key'"
        )
    finally:
        await c.close()
    if not ok:
        await engine.dispose()
        pytest.skip("resume-dispatch migration not applied")

    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    manager = await create_checkpoint_manager(URL, min_size=2, max_size=4)
    set_checkpoint_manager(manager)

    async def override():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_session] = override
    app.dependency_overrides[get_embedder] = lambda: DeterministicEmbedder()
    transport = ASGITransport(app=app, client=("203.0.113.10", 12345), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield {"http": http, "maker": maker, "manager": manager, "engine": engine}
    app.dependency_overrides.clear()
    set_checkpoint_manager(None)
    await close_checkpoint_manager(manager)
    await engine.dispose()


def _auth(user, role):
    token = create_access_token(
        user_id=user.id, tenant_id=user.tenant_id, token_version=user.token_version, roles=[role]
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_live_pg_http_approval_happy_path(env):
    """Authenticated HTTP approval resumes a real PG-checkpointed graph once."""
    http, maker, manager = env["http"], env["maker"], env["manager"]
    async with maker() as s:
        role_agent = (
            await s.execute(select(Role).where(Role.name == "manager"))
        ).scalar_one_or_none()
        role_sup = (
            await s.execute(select(Role).where(Role.name == "supervisor"))
        ).scalar_one_or_none()
        if role_agent is None:
            role_agent = Role(
                name="manager", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add(role_agent)
        if role_sup is None:
            role_sup = Role(
                name="supervisor", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add(role_sup)
        await s.flush()
        t = Tenant(name="live", domain=f"live-{uuid.uuid4().hex[:8]}.example")
        s.add(t)
        await s.flush()
        requester = User(
            email=f"req-{uuid.uuid4().hex[:8]}@e.com",
            full_name="req",
            password_hash=get_password_hash("pw"),
            tenant_id=t.id,
            is_active=True,
        )
        approver = User(
            email=f"app-{uuid.uuid4().hex[:8]}@e.com",
            full_name="app",
            password_hash=get_password_hash("pw"),
            tenant_id=t.id,
            is_active=True,
        )
        s.add_all([requester, approver])
        await s.flush()
        s.add_all(
            [
                UserRole(user_id=requester.id, role_id=role_agent.id),
                UserRole(user_id=approver.id, role_id=role_sup.id),
            ]
        )
        conv = Conversation(tenant_id=t.id, channel="chat", language="ar")
        s.add(conv)
        await s.flush()
        customer = await make_customer(s, t)
        await s.commit()
        await s.refresh(requester)
        tenant_id, conv_id = t.id, conv.id
        req_id = requester.id
        customer_id = customer.id
        principal = Principal(user=requester, tenant_id=t.id, roles=("manager",))

    # Pause a graph on the live PG checkpointer using a deterministic proposal.
    state = {
        "conversation_id": str(conv_id),
        "tenant_id": str(tenant_id),
        "actor_id": str(req_id),
        "user_message": "طلب استرجاع",
        "user_language": "ar",
        "turn_count": 0,
        "max_turns": 10,
        "llm_tool_proposal": [
            {
                "name": "create_support_case",
                "arguments": {
                    "customer_id": str(customer_id),
                    "subject": "استرجاع",
                    "description": "تفاصيل الطلب",
                },
            }
        ],
    }
    ctx = AgentExecutionContext(
        principal=principal,
        conversation_id=conv_id,
        execution_thread=thread_id_for(tenant_id, conv_id, 0),
        turn_index=0,
        initial_input=state,
    )
    config = execution_config(ctx)
    async with maker() as graph_session:
        compiled = build_agent_graph(ctx, session=graph_session).compile(
            checkpointer=manager.checkpointer
        )
        with (
            patch.object(chat_module, "OllamaChatClient") as chat_cls,
            patch("app.services.embeddings.OllamaEmbeddingClient") as emb_cls,
        ):
            chat_cls.return_value.generate = AsyncMock(return_value="بانتظار الموافقة")
            emb_cls.return_value.embed = AsyncMock(
                return_value=__import__(
                    "app.services.embeddings", fromlist=["EmbeddingResult"]
                ).EmbeddingResult(vectors=[[0.0] * 768], model="test", dimensions=768)
            )
            first = await compiled.ainvoke(state, config=config)
    assert first.get("__interrupt__")
    approval_id = (first.get("pending_approvals") or [])[0]["approval_id"]

    # Authenticated HTTP approval + trusted resume.
    with (
        patch.object(chat_module, "OllamaChatClient") as chat_cls,
        patch("app.services.embeddings.OllamaEmbeddingClient") as emb_cls,
    ):
        chat_cls.return_value.generate = AsyncMock(return_value="تم التنفيذ")
        emb_cls.return_value.embed = AsyncMock(
            return_value=__import__(
                "app.services.embeddings", fromlist=["EmbeddingResult"]
            ).EmbeddingResult(vectors=[[0.0] * 768], model="test", dimensions=768)
        )
        r = await http.post(
            f"/api/v1/agents/runs/{conv_id}/0/resume",
            json={"approval_id": approval_id, "decision": "approved"},
            headers=_auth(approver, "supervisor"),
        )
    assert r.status_code == 200, r.text

    async with maker() as s:
        approval = (
            await s.execute(select(Approval).where(Approval.id == uuid.UUID(approval_id)))
        ).scalar_one()
        assert approval.status == "approved"
        assert approval.executed_at is not None
        interactions = (
            (
                await s.execute(
                    select(Interaction).where(
                        Interaction.approval_id == approval.id, Interaction.status == "completed"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(interactions) == 1
        dispatch = (
            await s.execute(select(ResumeDispatch).where(ResumeDispatch.approval_id == approval.id))
        ).scalar_one()
        assert dispatch.status == "completed"


@pytest.mark.asyncio
async def test_live_pg_http_rejection_cancels_and_never_executes(env):
    """Authenticated rejection reaches a terminal state and never runs WRITE."""
    http, maker, manager = env["http"], env["maker"], env["manager"]
    async with maker() as s:
        role_agent = (
            await s.execute(select(Role).where(Role.name == "manager"))
        ).scalar_one_or_none()
        role_sup = (
            await s.execute(select(Role).where(Role.name == "supervisor"))
        ).scalar_one_or_none()
        if role_agent is None:
            role_agent = Role(
                name="manager", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add(role_agent)
        if role_sup is None:
            role_sup = Role(
                name="supervisor", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add(role_sup)
        await s.flush()
        t = Tenant(name="reject", domain=f"rej-{uuid.uuid4().hex[:8]}.example")
        s.add(t)
        await s.flush()
        requester = User(
            email=f"r-{uuid.uuid4().hex[:8]}@e.com",
            full_name="r",
            password_hash=get_password_hash("pw"),
            tenant_id=t.id,
            is_active=True,
        )
        approver = User(
            email=f"a-{uuid.uuid4().hex[:8]}@e.com",
            full_name="a",
            password_hash=get_password_hash("pw"),
            tenant_id=t.id,
            is_active=True,
        )
        s.add_all([requester, approver])
        await s.flush()
        s.add_all(
            [
                UserRole(user_id=requester.id, role_id=role_agent.id),
                UserRole(user_id=approver.id, role_id=role_sup.id),
            ]
        )
        conv = Conversation(tenant_id=t.id, channel="chat", language="ar")
        s.add(conv)
        await s.flush()
        customer = await make_customer(s, t)
        await s.commit()
        await s.refresh(requester)
        tenant_id, conv_id = t.id, conv.id
        req_id = requester.id
        customer_id = customer.id
        principal = Principal(user=requester, tenant_id=t.id, roles=("manager",))

    state = {
        "conversation_id": str(conv_id),
        "tenant_id": str(tenant_id),
        "actor_id": str(req_id),
        "user_message": "طلب استرجاع",
        "user_language": "ar",
        "turn_count": 0,
        "max_turns": 10,
        "llm_tool_proposal": [
            {
                "name": "create_support_case",
                "arguments": {
                    "customer_id": str(customer_id),
                    "subject": "استرجاع",
                    "description": "تفاصيل الطلب",
                },
            }
        ],
    }
    ctx = AgentExecutionContext(
        principal=principal,
        conversation_id=conv_id,
        execution_thread=thread_id_for(tenant_id, conv_id, 0),
        turn_index=0,
        initial_input=state,
    )
    config = execution_config(ctx)
    async with maker() as graph_session:
        compiled = build_agent_graph(ctx, session=graph_session).compile(
            checkpointer=manager.checkpointer
        )
        with (
            patch.object(chat_module, "OllamaChatClient") as chat_cls,
            patch("app.services.embeddings.OllamaEmbeddingClient") as emb_cls,
        ):
            chat_cls.return_value.generate = AsyncMock(return_value="بانتظار الموافقة")
            emb_cls.return_value.embed = AsyncMock(
                return_value=__import__(
                    "app.services.embeddings", fromlist=["EmbeddingResult"]
                ).EmbeddingResult(vectors=[[0.0] * 768], model="test", dimensions=768)
            )
            first = await compiled.ainvoke(state, config=config)
    assert first.get("__interrupt__")
    approval_id = (first.get("pending_approvals") or [])[0]["approval_id"]

    # Reject through the real HTTP endpoint.
    with (
        patch.object(chat_module, "OllamaChatClient") as chat_cls,
        patch("app.services.embeddings.OllamaEmbeddingClient") as emb_cls,
    ):
        chat_cls.return_value.generate = AsyncMock(return_value="مرفوض")
        emb_cls.return_value.embed = AsyncMock(
            return_value=__import__(
                "app.services.embeddings", fromlist=["EmbeddingResult"]
            ).EmbeddingResult(vectors=[[0.0] * 768], model="test", dimensions=768)
        )
        r = await http.post(
            f"/api/v1/agents/runs/{conv_id}/0/resume",
            json={"approval_id": approval_id, "decision": "rejected"},
            headers=_auth(approver, "supervisor"),
        )
        assert r.status_code == 200, r.text
        # Duplicate rejection / resume cannot execute the WRITE.
        r2 = await http.post(
            f"/api/v1/agents/runs/{conv_id}/0/resume",
            json={"approval_id": approval_id, "decision": "rejected"},
            headers=_auth(approver, "supervisor"),
        )
        assert r2.status_code == 200, r2.text

    async with maker() as s:
        approval = (
            await s.execute(select(Approval).where(Approval.id == uuid.UUID(approval_id)))
        ).scalar_one()
        assert approval.status == "rejected"
        assert approval.executed_at is None
        interactions = (
            (await s.execute(select(Interaction).where(Interaction.approval_id == approval.id)))
            .scalars()
            .all()
        )
        assert not [i for i in interactions if i.status == "completed"]
        dispatches = (
            (
                await s.execute(
                    select(ResumeDispatch).where(ResumeDispatch.approval_id == approval.id)
                )
            )
            .scalars()
            .all()
        )
        assert not [d for d in dispatches if d.status in {"pending", "processing"}]

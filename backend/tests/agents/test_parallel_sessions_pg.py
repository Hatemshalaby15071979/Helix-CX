"""Real-PG parallel session-isolation test (P4.4.3)."""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.context import AgentExecutionContext, thread_id_for
from app.agents.contracts import AgentResult, AgentRole, AgentTask
from app.agents.scheduler import execute_plan
from app.core.deps import Principal
from app.models import Role, Tenant, User, UserRole


def _task(tenant_id, requester_id, agent=AgentRole.KNOWLEDGE):
    return AgentTask(
        parent_execution_id=uuid.uuid4(), conversation_id=uuid.uuid4(),
        tenant_id=tenant_id, requester_id=requester_id, assigned_agent=agent,
        intent="knowledge", validated_input={"message": "q"},
        approved_capabilities=frozenset(),
    )


@pytest.mark.asyncio
async def test_parallel_read_execution_on_postgres():
    """Independent READ tasks use separate sessions when PostgreSQL is available."""
    url = os.environ.get("TEST_PARALLEL_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("TEST_PARALLEL_DATABASE_URL required for isolated parallel session test")
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from app.db import Base
    from app.agents.context import AgentExecutionContext, thread_id_for
    from app.agents.scheduler import execute_plan
    from app.core.deps import Principal
    from app.models import Role, Tenant, User, UserRole

    engine = create_async_engine(url, pool_pre_ping=True)
    # Migrations already created the schema; do not run create_all here (it
    # conflicts with the session-scoped conftest engine on the same database).
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        tenant = Tenant(name="parallel", domain=f"p-{uuid.uuid4().hex[:8]}.example")
        s.add(tenant)
        await s.flush()
        role = (await s.execute(select(Role).where(Role.name == "manager"))).scalar_one_or_none()
        if role is None:
            role = Role(name="manager", description="", is_system_role=True, hierarchy=0, is_active=True)
            s.add(role)
            await s.flush()
        actor = User(email=f"u-{uuid.uuid4().hex[:10]}@e.com", full_name="u", password_hash="x",
                     tenant_id=tenant.id, is_active=True)
        s.add(actor)
        await s.flush()
        s.add(UserRole(user_id=actor.id, role_id=role.id))
        await s.commit()
        ctx = AgentExecutionContext(
            principal=Principal(user=actor, tenant_id=tenant.id, roles=("manager",)),
            conversation_id=uuid.uuid4(),
            execution_thread=thread_id_for(tenant.id, uuid.uuid4(), 0), turn_index=0,
        )
        seen_sessions = []

        async def fake_specialist(task, context, session, prior_results=None):
            seen_sessions.append(id(session))
            return AgentResult(agent=task.assigned_agent, task_id=task.task_id, status="completed")

        with __import__("unittest.mock", fromlist=["patch"]).patch(
            "app.agents.specialists.run_specialist", fake_specialist
        ):
            results, reason, events = await execute_plan(ctx, s, [
                _task(ctx.tenant_id, ctx.user_id),
                _task(ctx.tenant_id, ctx.user_id, agent=AgentRole.CRM),
            ])
    await engine.dispose()
    assert reason is None
    assert len(seen_sessions) == 2
    assert len(set(seen_sessions)) == 2, "parallel tasks must not share an AsyncSession"



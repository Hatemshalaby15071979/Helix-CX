"""Targeted P4.2.2 security/concurrency regression tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import select

from app.agents.context import (
    AgentContextError,
    thread_id_for,
    validate_state_against_context,
)
from app.agents.graph import execution_config
from app.models import Conversation, Interaction
from app.services.approvals import ApprovalAlreadyExecutedError, execute_approved

from ._helpers import make_context, make_customer, make_user

pytestmark = [pytest.mark.usefixtures("test_roles")]


def _state(conv, actor, tenant, **overrides):
    base = {
        "conversation_id": str(conv.id),
        "tenant_id": str(tenant.id),
        "actor_id": str(actor.id),
        "user_message": "طلب",
        "user_language": "ar",
        "turn_count": 0,
        "max_turns": 10,
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_cross_tenant_state_validation_rejected(db_session, test_tenant):
    from app.models import Tenant

    other = Tenant(
        name="other",
        domain=f"o-{uuid.uuid4().hex[:8]}.example.com",
        email=f"o-{uuid.uuid4().hex[:8]}@e.com",
        is_active=True,
    )
    db_session.add(other)
    await db_session.commit()
    await db_session.refresh(other)
    actor = await make_user(db_session, test_tenant, ("manager",))
    conv = Conversation(tenant_id=test_tenant.id, channel="chat", language="ar")
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)
    ctx = make_context(actor, test_tenant, ("manager",), conv.id)

    with pytest.raises(AgentContextError):
        validate_state_against_context(
            {
                "tenant_id": str(other.id),
                "actor_id": str(actor.id),
                "conversation_id": str(conv.id),
            },
            ctx,
        )


@pytest.mark.asyncio
async def test_execution_config_drops_sensitive_caller_keys(db_session, test_tenant):
    actor = await make_user(db_session, test_tenant, ("agent",))
    conv = Conversation(tenant_id=test_tenant.id, channel="chat", language="ar")
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)
    ctx = make_context(actor, test_tenant, ("agent",), conv.id, turn_index=2)
    cfg = execution_config(
        ctx,
        {
            "configurable": {
                "thread_id": "evil",
                "checkpoint_ns": "evil",
                "tenant_id": "evil",
                "actor_id": "evil",
            },
            "metadata": {"x": 1},
        },
    )
    assert cfg["configurable"]["thread_id"] == thread_id_for(test_tenant.id, conv.id, 2)
    assert cfg["configurable"]["checkpoint_ns"] == ""
    assert "tenant_id" not in cfg["configurable"] or cfg["configurable"].get("tenant_id") == str(
        test_tenant.id
    )
    assert "actor_id" not in cfg["configurable"] or cfg["configurable"].get("actor_id") == str(
        actor.id
    )


@pytest.mark.asyncio
async def test_duplicate_approved_execution_is_idempotent(db_session, test_tenant):
    manager = await make_user(db_session, test_tenant, ("manager",))
    supervisor = await make_user(db_session, test_tenant, ("supervisor",))
    customer = await make_customer(db_session, test_tenant)

    from app.core.deps import Principal
    from app.services.approvals import request_action_approval

    principal = Principal(user=manager, tenant_id=test_tenant.id, roles=("manager",))
    approval = await request_action_approval(
        db_session,
        principal,
        tool_name="create_support_case",
        parameters={
            "customer_id": str(customer.id),
            "subject": "طلب استرجاع",
            "description": "تفاصيل الطلب",
        },
        description="test",
    )
    approval.status = "approved"
    approval.approver_id = supervisor.id
    approval.approved_at = datetime.now(UTC)
    await db_session.commit()

    first = await execute_approved(db_session, principal, approval_id=approval.id)
    assert first[0].executed_at is not None
    with pytest.raises(ApprovalAlreadyExecutedError):
        await execute_approved(db_session, principal, approval_id=approval.id)

    interactions = (
        (
            await db_session.execute(
                select(Interaction).where(
                    Interaction.tenant_id == test_tenant.id,
                    Interaction.tool_name == "create_support_case",
                )
            )
        )
        .scalars()
        .all()
    )
    completed = [i for i in interactions if i.status == "completed"]
    assert len(completed) == 1


@pytest.mark.asyncio
async def test_tenant_scoped_checkpointer_rejects_cross_tenant_thread(db_session, test_tenant):
    from app.agents.checkpointer import TenantScopedCheckpointSaver
    from app.models import Tenant

    other = Tenant(
        name="other2",
        domain=f"o2-{uuid.uuid4().hex[:8]}.example.com",
        email=f"o2-{uuid.uuid4().hex[:8]}@e.com",
        is_active=True,
    )
    db_session.add(other)
    await db_session.commit()
    await db_session.refresh(other)
    await make_user(db_session, test_tenant, ("manager",))
    conv = Conversation(tenant_id=test_tenant.id, channel="chat", language="ar")
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)

    inner = MemorySaver()
    scoped = TenantScopedCheckpointSaver(inner, str(test_tenant.id))
    bad_config = {
        "configurable": {"thread_id": f"agent-{other.id}-{conv.id}-t0", "checkpoint_ns": ""}
    }
    with pytest.raises(PermissionError):
        await scoped.aget_tuple(bad_config)


@pytest.mark.asyncio
async def test_tool_error_sanitization_does_not_leak_secret_marker(db_session, test_tenant):
    from app.agents.tool_adapters import run_tool_in_session
    from app.core.deps import Principal

    # unknown tool should return stable code, not raw internal text
    agent = await make_user(db_session, test_tenant, ("manager",))
    principal = Principal(user=agent, tenant_id=test_tenant.id, roles=("manager",))
    result = await run_tool_in_session(db_session, principal, "nonexistent_tool", {})
    status = result["status"] if isinstance(result, dict) else getattr(result, "status", None)
    error = result.get("error") if isinstance(result, dict) else getattr(result, "error", None)
    assert status == "failed"
    assert isinstance(error, str)
    assert "Traceback" not in error

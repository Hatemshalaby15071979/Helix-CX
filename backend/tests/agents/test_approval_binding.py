"""Approval ownership binding tests (P4.2.8-A).

Logic tests run on the default (SQLite) suite. Real-PostgreSQL tests verify the
composite tenant-aware FK and substitution rejection; they run only when the
target DB has migration a9b7c3d1e4f2 and TEST_POSTGRES_DATABASE_URL is set.
"""

from __future__ import annotations

import os
import uuid

import pytest

from app.core.deps import Principal
from app.models import Conversation
from app.services.approvals import (
    ApprovalError,
    ApprovalPayloadChangedError,
    execute_approved,
    request_action_approval,
)

pytestmark = pytest.mark.usefixtures("test_roles")


async def _seed(session, tenant, roles=("manager",)):
    from tests.agents._helpers import make_customer, make_user

    approver = await make_user(session, tenant, ("manager",))
    agent = await make_user(session, tenant, roles)
    customer = await make_customer(session, tenant)
    conv = Conversation(tenant_id=tenant.id, channel="chat", language="ar")
    session.add(conv)
    await session.flush()
    return approver, agent, customer, conv


@pytest.mark.asyncio
async def test_approval_persists_binding(db_session, test_tenant):
    approver, agent, customer, conv = await _seed(db_session, test_tenant)
    thread = f"agent-{test_tenant.id}-{conv.id}-t0"
    principal = Principal(user=agent, tenant_id=test_tenant.id, roles=("manager",))
    approval = await request_action_approval(
        db_session,
        principal,
        tool_name="create_support_case",
        parameters={
            "customer_id": str(customer.id),
            "subject": "subject",
            "description": "details",
        },
        description="bound",
        conversation_id=conv.id,
        execution_thread=thread,
    )
    assert approval.conversation_id == conv.id
    assert approval.execution_thread == thread


@pytest.mark.asyncio
async def test_binding_is_part_of_idempotency_key(db_session, test_tenant):
    approver, agent, customer, conv = await _seed(db_session, test_tenant)
    principal = Principal(user=agent, tenant_id=test_tenant.id, roles=("manager",))
    args = {
        "tool_name": "create_support_case",
        "parameters": {
            "customer_id": str(customer.id),
            "subject": "subject",
            "description": "details",
        },
        "description": "bound",
    }
    a1 = await request_action_approval(
        db_session, principal, **args, conversation_id=conv.id, execution_thread="t0"
    )
    a2 = await request_action_approval(
        db_session, principal, **args, conversation_id=conv.id, execution_thread="t0"
    )
    a3 = await request_action_approval(
        db_session, principal, **args, conversation_id=conv.id, execution_thread="t1"
    )
    assert a1.id == a2.id  # identical binding -> same row
    assert a3.id != a1.id  # different execution -> new row


@pytest.mark.asyncio
async def test_execute_rejects_wrong_conversation_and_thread(db_session, test_tenant):
    approver, agent, customer, conv = await _seed(db_session, test_tenant)
    thread = f"agent-{test_tenant.id}-{conv.id}-t0"
    principal = Principal(user=agent, tenant_id=test_tenant.id, roles=("manager",))
    approval = await request_action_approval(
        db_session,
        principal,
        tool_name="create_support_case",
        parameters={
            "customer_id": str(customer.id),
            "subject": "subject",
            "description": "details",
        },
        description="bound",
        conversation_id=conv.id,
        execution_thread=thread,
    )
    approval.status = "approved"
    approval.approver_id = approver.id
    approval.approved_at = approval.requested_at
    await db_session.commit()

    # Wrong conversation -> rejected before any business action.
    with pytest.raises(ApprovalPayloadChangedError):
        await execute_approved(
            db_session,
            principal,
            approval_id=approval.id,
            conversation_id=uuid.uuid4(),
            execution_thread=thread,
        )
    # Wrong thread -> rejected.
    with pytest.raises(ApprovalPayloadChangedError):
        await execute_approved(
            db_session,
            principal,
            approval_id=approval.id,
            conversation_id=conv.id,
            execution_thread="attacker-thread",
        )


@pytest.mark.asyncio
async def test_rejects_foreign_conversation_at_request(db_session, test_tenant):
    from app.models import Tenant

    other = Tenant(
        name="o", domain=f"o-{uuid.uuid4().hex[:8]}.test", email="o@x.com", is_active=True
    )
    db_session.add(other)
    await db_session.flush()
    foreign_conv = Conversation(tenant_id=other.id, channel="chat", language="ar")
    db_session.add(foreign_conv)
    await db_session.flush()
    approver, agent, customer, conv = await _seed(db_session, test_tenant)
    principal = Principal(user=agent, tenant_id=test_tenant.id, roles=("manager",))
    with pytest.raises(ApprovalError):
        await request_action_approval(
            db_session,
            principal,
            tool_name="create_support_case",
            parameters={
                "customer_id": str(customer.id),
                "subject": "subject",
                "description": "details",
            },
            description="bound",
            conversation_id=foreign_conv.id,
        )


# --- Real PostgreSQL composite-FK test ------------------------------------


@pytest.mark.asyncio
async def test_pg_composite_fk_rejects_cross_tenant_conversation(test_tenant):
    url = os.environ.get("TEST_POSTGRES_DATABASE_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_DATABASE_URL not set")
    import asyncpg

    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = await asyncpg.connect(dsn, timeout=5)
    try:
        has_fk = await conn.fetchval(
            "SELECT 1 FROM pg_constraint WHERE conname='fk_approvals_tenant_conversation'"
        )
        if not has_fk:
            pytest.skip("approval-binding migration not applied to target DB")
        tenant_a = test_tenant.id
        foreign_tenant = uuid.uuid4()
        # Seed a conversation owned by a different tenant.
        await conn.execute(
            "INSERT INTO tenants(id,name,domain,settings,is_active,created_at,updated_at) "
            "VALUES($1,'f',$2,'{}'::json,true,now(),now()) ON CONFLICT DO NOTHING",
            foreign_tenant,
            f"fk-{uuid.uuid4().hex[:8]}.test",
        )
        foreign_conv = uuid.uuid4()
        await conn.execute(
            "INSERT INTO conversations(id,tenant_id,channel,language,started_at,created_at,"
            "updated_at,context,tags,status,priority) "
            "VALUES($1,$2,'chat','ar',now(),now(),now(),'{}'::json,'[]'::json,'active','normal')",
            foreign_conv,
            foreign_tenant,
        )
        # Attempt an approval in tenant A pointing at tenant B's conversation.
        with pytest.raises(asyncpg.exceptions.ForeignKeyViolationError):
            await conn.execute(
                "INSERT INTO approvals(id,tenant_id,requester_id,conversation_id,action_type,"
                "action_description,action_details,tool_parameters,status,priority,requested_at,"
                "is_escalated,escalation_level,review_required,can_auto_approve) "
                "VALUES($1,$2,$3,$4,'tool_use','x','{}'::json,'{}'::json,'pending','normal',now(),false,0,true,false)",
                uuid.uuid4(),
                tenant_a,
                test_tenant.id,
                foreign_conv,
            )
    finally:
        await conn.close()

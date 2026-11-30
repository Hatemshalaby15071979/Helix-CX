"""Durable resume-dispatch outbox tests (P4.2.9-A/D).

Concurrency/lease semantics require PostgreSQL FOR UPDATE SKIP LOCKED and a
real connection pool; those tests use their own engine and skip on SQLite.
SQLite-only idempotency of the outbox key is still tested via db_session.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import Base
from app.models import Approval
from app.models.resume_dispatch import DispatchStatus, ResumeDispatch
from app.services.resume_dispatcher import (
    claim_dispatches,
    enqueue_dispatch,
    fail_dispatch,
    process_dispatch,
)

pytestmark = pytest.mark.usefixtures("test_roles")


@pytest_asyncio.fixture
async def pg_maker():
    """A pooled PG engine (NOT conftest's StaticPool) for real concurrency."""
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("PostgreSQL required for outbox concurrency tests")
    engine = create_async_engine(url, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield maker
    finally:
        await engine.dispose()


async def _seed(maker, tenant_id):
    """Real approval + conversation rows so dispatch FKs are satisfied."""
    from sqlalchemy import select

    from app.models import Conversation, Role, User, UserRole

    async with maker() as s:
        role = (await s.execute(select(Role).where(Role.name == "manager"))).scalar_one_or_none()
        if role is None:
            role = Role(
                name="manager", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add(role)
            await s.flush()
        user = User(
            email=f"u-{uuid.uuid4().hex[:10]}@e.com",
            full_name="u",
            password_hash="x",
            tenant_id=tenant_id,
            is_active=True,
        )
        s.add(user)
        await s.flush()
        s.add(UserRole(user_id=user.id, role_id=role.id))
        conv = Conversation(tenant_id=tenant_id, channel="chat", language="ar")
        s.add(conv)
        await s.flush()
        approval = Approval(
            tenant_id=tenant_id,
            requester_id=user.id,
            approver_id=user.id,
            action_type="tool_use",
            action_description="x",
            action_details={},
            tool_parameters={},
            status="approved",
            priority="normal",
            is_escalated=False,
            escalation_level=0,
            review_required=True,
            can_auto_approve=False,
        )
        s.add(approval)
        await s.commit()
        return approval.id, conv.id


def _row(
    tenant_id,
    approval_id,
    conversation_id,
    *,
    status=DispatchStatus.PENDING,
    attempts=0,
    next_attempt_at=None,
    lease_expires_at=None,
):
    now = datetime.now(UTC)
    return ResumeDispatch(
        tenant_id=tenant_id,
        approval_id=approval_id,
        conversation_id=conversation_id,
        turn_index=0,
        execution_thread=f"agent-{tenant_id}-{conversation_id}-t0",
        idempotency_key=f"resume:{approval_id}:0",
        status=status,
        attempts=attempts,
        next_attempt_at=next_attempt_at or now,
        lease_expires_at=lease_expires_at,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_enqueue_is_idempotent(pg_maker, test_tenant):
    aid, cid = await _seed(pg_maker, test_tenant.id)
    async with pg_maker() as s:
        d1 = await enqueue_dispatch(
            s,
            tenant_id=test_tenant.id,
            approval_id=aid,
            conversation_id=cid,
            turn_index=0,
            execution_thread="t0",
        )
        d2 = await enqueue_dispatch(
            s,
            tenant_id=test_tenant.id,
            approval_id=aid,
            conversation_id=cid,
            turn_index=0,
            execution_thread="t0",
        )
        await s.commit()
        assert d1.id == d2.id


@pytest.mark.asyncio
async def test_claim_once_and_skip_locked(pg_maker, test_tenant):
    from sqlalchemy import delete

    aid, cid = await _seed(pg_maker, test_tenant.id)
    async with pg_maker() as s:
        await s.execute(delete(ResumeDispatch))  # isolate this test's event
        s.add(_row(test_tenant.id, aid, cid))
        await s.commit()

    async def claim(w):
        async with pg_maker() as s:
            rows = await claim_dispatches(s, worker_id=w, limit=1)
            await s.commit()
            return [str(r.id) for r in rows]

    ra, rb = await asyncio.gather(claim("worker-a"), claim("worker-b"))
    assert len(set(ra + rb)) == 1, "exactly one worker claims the event"


@pytest.mark.asyncio
async def test_expired_lease_is_recovered(pg_maker, test_tenant):
    aid, cid = await _seed(pg_maker, test_tenant.id)
    async with pg_maker() as s:
        s.add(
            _row(
                test_tenant.id,
                aid,
                cid,
                status=DispatchStatus.PROCESSING,
                attempts=1,
                lease_expires_at=datetime.now(UTC) - timedelta(seconds=5),
            )
        )
        await s.commit()
    async with pg_maker() as s:
        rows = await claim_dispatches(s, worker_id="recoverer", limit=1)
        await s.commit()
        assert len(rows) == 1 and rows[0].worker_id == "recoverer"


@pytest.mark.asyncio
async def test_completed_event_not_reclaimed(pg_maker, test_tenant):
    aid, cid = await _seed(pg_maker, test_tenant.id)
    async with pg_maker() as s:
        s.add(_row(test_tenant.id, aid, cid, status=DispatchStatus.COMPLETED))
        await s.commit()
    async with pg_maker() as s:
        assert await claim_dispatches(s, worker_id="w", limit=1) == []


@pytest.mark.asyncio
async def test_retry_then_terminal_failure(pg_maker, test_tenant):
    aid, cid = await _seed(pg_maker, test_tenant.id)
    row_id = None
    async with pg_maker() as s:
        r = _row(test_tenant.id, aid, cid, status=DispatchStatus.PROCESSING, attempts=5)
        r.worker_id = "w"
        s.add(r)
        await s.commit()
        row_id = r.id
    async with pg_maker() as s:
        await fail_dispatch(s, row_id, worker_id="w", error_code="RuntimeError", max_attempts=5)
        await s.refresh(await s.get(ResumeDispatch, row_id))
        obj = await s.get(ResumeDispatch, row_id)
        assert obj.status == DispatchStatus.FAILED and obj.last_error_code == "RuntimeError"


@pytest.mark.asyncio
async def test_cancelled_dispatch_not_reclaimed(pg_maker, test_tenant):
    aid, cid = await _seed(pg_maker, test_tenant.id)
    async with pg_maker() as s:
        s.add(_row(test_tenant.id, aid, cid, status=DispatchStatus.CANCELLED))
        await s.commit()
    async with pg_maker() as s:
        assert await claim_dispatches(s, worker_id="w", limit=1) == []


@pytest.mark.asyncio
async def test_process_dispatch_completes_once(pg_maker, test_tenant):
    aid, cid = await _seed(pg_maker, test_tenant.id)
    async with pg_maker() as s:
        d = _row(test_tenant.id, aid, cid)
        s.add(d)
        await s.commit()
        did = d.id
    calls = []

    async def fake_resume(session, dispatch):
        calls.append(dispatch.id)

    r1 = await process_dispatch(pg_maker, did, worker_id="w1", resume_fn=fake_resume)
    r2 = await process_dispatch(pg_maker, did, worker_id="w2", resume_fn=fake_resume)
    assert r1 == "completed" and r2 == "not_claimed" and len(calls) == 1


@pytest.mark.asyncio
async def test_crash_after_business_commit_recovers_without_duplicate(pg_maker, test_tenant):
    """Business commits, dispatcher crashes before COMPLETED; a new worker recovers."""
    from sqlalchemy import select

    from app.agents.tool_adapters import execute_approved_tool
    from app.core.deps import Principal
    from app.models import Interaction, User
    from app.services.approvals import request_action_approval
    from app.services.resume_dispatcher import complete_dispatch as _complete
    from tests.agents._helpers import make_customer, make_user

    async with pg_maker() as s:
        requester = await make_user(s, test_tenant, ("manager",))
        approver = await make_user(s, test_tenant, ("manager",))
        customer = await make_customer(s, test_tenant)
        principal = Principal(user=requester, tenant_id=test_tenant.id, roles=("manager",))
        approval = await request_action_approval(
            s,
            principal,
            tool_name="create_support_case",
            parameters={
                "customer_id": str(customer.id),
                "subject": "crash",
                "description": "تفاصيل الطلب",
            },
            description="crash test",
        )
        approval.status = "approved"
        approval.approver_id = approver.id
        approval.approved_at = datetime.now(UTC)
        await s.commit()
        aid, tenant_id = approval.id, test_tenant.id
        req_id = requester.id
        conv_id = uuid.uuid4()
        dispatch = await enqueue_dispatch(
            s,
            tenant_id=tenant_id,
            approval_id=aid,
            conversation_id=conv_id,
            turn_index=0,
            execution_thread=f"agent-{tenant_id}-{conv_id}-t0",
        )
        await s.commit()
        did = dispatch.id

    # Worker 1 claims the event.
    async with pg_maker() as s:
        claimed = await claim_dispatches(s, worker_id="crashed-worker", limit=1)
        assert any(r.id == did for r in claimed)
        await s.commit()

    # Business action commits; no dispatch acknowledgement follows (crash).
    async with pg_maker() as s:
        p = Principal(user=await s.get(User, req_id), tenant_id=tenant_id, roles=("manager",))
        first = await execute_approved_tool(s, p, aid)
        first = first if isinstance(first, dict) else vars(first)
        assert first["status"] == "completed"
        first_interaction = first["interaction_id"]

    # Expire the lease so the stranded event is claimable again.
    async with pg_maker() as s:
        row = await s.get(ResumeDispatch, did)
        row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await s.commit()
    async with pg_maker() as s:
        claimed = await claim_dispatches(s, worker_id="recovery-worker", limit=1)
        assert any(r.id == did for r in claimed)
        await s.commit()

    # Worker 2 retrieves the persisted result; no duplicate business action.
    async with pg_maker() as s:
        p = Principal(user=await s.get(User, req_id), tenant_id=tenant_id, roles=("manager",))
        second = await execute_approved_tool(s, p, aid)
        second = second if isinstance(second, dict) else vars(second)
        assert second["status"] == "completed"
        assert second["interaction_id"] == first_interaction
        await _complete(s, did, worker_id="recovery-worker")
        row = await s.get(ResumeDispatch, did)
        assert row.status == DispatchStatus.COMPLETED

    async with pg_maker() as s:
        rows = (
            (await s.execute(select(Interaction).where(Interaction.approval_id == aid)))
            .scalars()
            .all()
        )
        assert len([i for i in rows if i.status == "completed"]) == 1

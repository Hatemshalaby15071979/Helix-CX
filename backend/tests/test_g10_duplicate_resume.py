"""G10: Duplicate resume fix with atomic claim + concurrency tests.

This test demonstrates the race condition where both the inline API path
and the dispatcher can process the same PENDING resume_dispatch row.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.services.chat as chat_module
from app.db import Base
from app.models import Approval, AuditEvent, Conversation, Interaction, Role, User, UserRole
from app.models.resume_dispatch import DispatchStatus, ResumeDispatch
from app.services.resume_dispatcher import (
    atomic_claim_by_id,
    claim_dispatches,
    complete_dispatch,
)

pytestmark = pytest.mark.usefixtures("test_roles")


@pytest_asyncio.fixture
async def mock_checkpoint_manager():
    """Mock checkpoint manager for tests that need resume_from_dispatch.

    Uses MemorySaver which is a real LangGraph checkpointer implementation
    suitable for testing, instead of MagicMock which breaks LangGraph internals.
    """
    manager = MagicMock()
    # MemorySaver is a real checkpointer implementation for testing
    manager.checkpointer = MemorySaver()
    return manager


@pytest_asyncio.fixture
async def mock_ollama_chat_client():
    """Mock OllamaChatClient to avoid needing a real Ollama service."""
    with patch.object(chat_module, "OllamaChatClient") as chat_cls:
        mock_client = AsyncMock()
        mock_client.generate = AsyncMock(return_value="تمت المعالجة")
        chat_cls.return_value = mock_client
        yield mock_client


@pytest_asyncio.fixture
async def pg_maker():
    """A pooled PG engine for real concurrency tests."""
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


async def _seed(pg_maker, tenant_id):
    """Create real approval + conversation rows so dispatch FKs are satisfied."""
    async with pg_maker() as s:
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
    suffix="",
):
    now = datetime.now(UTC)
    return ResumeDispatch(
        tenant_id=tenant_id,
        approval_id=approval_id,
        conversation_id=conversation_id,
        turn_index=0,
        execution_thread=f"agent-{tenant_id}-{conversation_id}-t0",
        idempotency_key=f"resume:{approval_id}:0{suffix}",
        status=status,
        attempts=attempts,
        next_attempt_at=next_attempt_at or now,
        lease_expires_at=lease_expires_at,
        created_at=now,
        updated_at=now,
    )


async def _inline_api_resume(
    session: AsyncSession, dispatch: ResumeDispatch, mock_checkpoint_manager=None
) -> str:
    """Simulate the inline API path: atomically claim then process and complete."""
    # This is what agents.py does now: atomic_claim_by_id then resume_from_dispatch
    from app.agents.checkpointer import set_checkpoint_manager
    from app.services.agent_resume import ResumeIdentity, resume_from_dispatch
    from app.services.resume_dispatcher import atomic_claim_by_id, complete_dispatch

    if mock_checkpoint_manager:
        set_checkpoint_manager(mock_checkpoint_manager)

    # Atomic claim - this is the G10 fix
    claimed_dispatch = await atomic_claim_by_id(
        session, dispatch_id=dispatch.id, worker_id="api-inline"
    )
    # If claim failed, another worker already claimed it; do not process.
    if claimed_dispatch is None:
        return "not_claimed"

    identity = ResumeIdentity(
        tenant_id=claimed_dispatch.tenant_id,
        approval_id=claimed_dispatch.approval_id,
        conversation_id=claimed_dispatch.conversation_id,
        turn_index=claimed_dispatch.turn_index,
        execution_thread=claimed_dispatch.execution_thread,
    )
    await resume_from_dispatch(session, identity)
    await complete_dispatch(session, claimed_dispatch.id, worker_id="api-inline")
    return "completed"


@pytest.mark.asyncio
async def test_duplicate_resume_inline_vs_dispatcher(
    pg_maker, test_tenant, mock_checkpoint_manager, mock_ollama_chat_client
):
    """
    G10 FAILING TEST: Demonstrates the race condition where both the inline
    API path and the dispatcher process the same PENDING row.

    Expected behavior after fix: Exactly one party processes the row; the other
    gets a clean no-op (not_claimed or already_completed).
    """
    aid, cid = await _seed(pg_maker, test_tenant.id)

    # Create a single PENDING dispatch
    dispatch_id = None
    async with pg_maker() as s:
        d = _row(test_tenant.id, aid, cid)
        s.add(d)
        await s.commit()
        dispatch_id = d.id

    # Simulate concurrent processing:
    # Worker 1: Inline API path (no claim, direct process + complete)
    # Worker 2: Dispatcher path (claim + process + complete)

    results = []

    async def inline_worker():
        async with pg_maker() as s:
            # Inline path doesn't claim - directly processes
            row = await s.get(ResumeDispatch, dispatch_id)
            if row and row.status == DispatchStatus.PENDING:
                result = await _inline_api_resume(s, row, mock_checkpoint_manager)
                results.append(("inline", result))
            else:
                results.append(("inline", "not_pending"))

    async def dispatcher_worker():
        async with pg_maker() as s:
            # Dispatcher claims then processes
            claimed = await claim_dispatches(s, worker_id="dispatcher-1", limit=1)
            await s.commit()

            target = next((r for r in claimed if r.id == dispatch_id), None)
            if target:
                # Simulate processing
                from app.services.agent_resume import ResumeIdentity, resume_from_dispatch

                identity = ResumeIdentity(
                    tenant_id=target.tenant_id,
                    approval_id=target.approval_id,
                    conversation_id=target.conversation_id,
                    turn_index=target.turn_index,
                    execution_thread=target.execution_thread,
                )
                await resume_from_dispatch(s, identity)
                await complete_dispatch(s, target.id, worker_id="dispatcher-1")
                results.append(("dispatcher", "completed"))
            else:
                results.append(("dispatcher", "not_claimed"))

    # Run both concurrently
    await asyncio.gather(inline_worker(), dispatcher_worker())

    # Check final state
    async with pg_maker() as s:
        row = await s.get(ResumeDispatch, dispatch_id)
        final_status = row.status if row else "missing"

        # Count how many times processing actually happened
        completed_count = sum(1 for _, r in results if r == "completed")

        # After fix: exactly one should complete
        # Before fix: both may complete (duplicate processing)
        assert completed_count == 1, (
            f"Expected exactly 1 completion, got {completed_count}: {results}"
        )
        assert final_status == DispatchStatus.COMPLETED


@pytest.mark.asyncio
async def test_duplicate_resume_two_dispatchers(
    pg_maker, test_tenant, mock_checkpoint_manager, mock_ollama_chat_client
):
    """
    G10 FAILING TEST: Two dispatcher workers racing for the same row.

    With FOR UPDATE SKIP LOCKED, this should already work correctly,
    but we verify it here as part of the fix.
    """
    aid, cid = await _seed(pg_maker, test_tenant.id)

    dispatch_id = None
    async with pg_maker() as s:
        d = _row(test_tenant.id, aid, cid)
        s.add(d)
        await s.commit()
        dispatch_id = d.id

    results = []

    async def dispatcher_worker(worker_id: str):
        async with pg_maker() as s:
            claimed = await claim_dispatches(s, worker_id=worker_id, limit=1)
            await s.commit()

            target = next((r for r in claimed if r.id == dispatch_id), None)
            if target:
                from app.services.agent_resume import ResumeIdentity, resume_from_dispatch

                identity = ResumeIdentity(
                    tenant_id=target.tenant_id,
                    approval_id=target.approval_id,
                    conversation_id=target.conversation_id,
                    turn_index=target.turn_index,
                    execution_thread=target.execution_thread,
                )
                await resume_from_dispatch(s, identity)
                await complete_dispatch(s, target.id, worker_id=worker_id)
                results.append((worker_id, "completed"))
            else:
                results.append((worker_id, "not_claimed"))

    await asyncio.gather(
        dispatcher_worker("dispatcher-a"),
        dispatcher_worker("dispatcher-b"),
    )

    async with pg_maker() as s:
        row = await s.get(ResumeDispatch, dispatch_id)
        final_status = row.status if row else "missing"

        completed_count = sum(1 for _, r in results if r == "completed")

        assert completed_count == 1, (
            f"Expected exactly 1 completion, got {completed_count}: {results}"
        )
        assert final_status == DispatchStatus.COMPLETED


@pytest.mark.asyncio
async def test_lease_expiry_reclaim(pg_maker, test_tenant):
    """
    Test that a crashed worker's lease expires and the row becomes reclaimable.
    """
    aid, cid = await _seed(pg_maker, test_tenant.id)

    dispatch_id = None
    async with pg_maker() as s:
        d = _row(
            test_tenant.id,
            aid,
            cid,
            status=DispatchStatus.PROCESSING,
            attempts=1,
            lease_expires_at=datetime.now(UTC) - timedelta(seconds=5),  # expired
        )
        d.worker_id = "crashed-worker"
        s.add(d)
        await s.commit()
        dispatch_id = d.id

    # New worker should be able to claim the expired lease
    async with pg_maker() as s:
        claimed = await claim_dispatches(s, worker_id="recovery-worker", limit=1)
        await s.commit()

        target = next((r for r in claimed if r.id == dispatch_id), None)
        assert target is not None, "Expired lease should be reclaimable"
        assert target.worker_id == "recovery-worker"
        assert target.status == DispatchStatus.CLAIMED
        assert target.attempts == 2  # incremented on re-claim


@pytest.mark.asyncio
async def test_terminal_status_not_reclaimable(pg_maker, test_tenant):
    """Test that COMPLETED, FAILED, CANCELLED are never reclaimed."""
    for status in [DispatchStatus.COMPLETED, DispatchStatus.FAILED, DispatchStatus.CANCELLED]:
        # Each status test needs its own approval (unique constraint on tenant_id + approval_id)
        aid, cid = await _seed(pg_maker, test_tenant.id)

        dispatch_id = None
        async with pg_maker() as s:
            d = _row(test_tenant.id, aid, cid, status=status)
            s.add(d)
            await s.commit()
            dispatch_id = d.id

        async with pg_maker() as s:
            claimed = await claim_dispatches(s, worker_id="w", limit=1)
            await s.commit()
            assert not any(r.id == dispatch_id for r in claimed), (
                f"{status} should not be reclaimable"
            )


# ---------------------------------------------------------------------------
# D3 acceptance: inline + 2 dispatchers over N rows, exactly once, no
# duplicate business/audit effects; lease-expiry reclaim without duplication.
# ---------------------------------------------------------------------------


async def _seed_tool_approvals(pg_maker, tenant, n: int):
    """Seed ``n`` approved, tool-bound approvals and return ids + principals.

    Uses the real ``request_action_approval`` and real tool registry so the
    executions below go through ``execute_approved`` (the production idempotent
    path) and emit real ``approval.executed`` audit events.
    """
    from app.services.approvals import request_action_approval
    from tests.agents._helpers import make_customer, make_user

    async with pg_maker() as s:
        role = (await s.execute(select(Role).where(Role.name == "manager"))).scalar_one_or_none()
        if role is None:
            s.add(
                Role(
                    name="manager",
                    description="",
                    is_system_role=True,
                    hierarchy=0,
                    is_active=True,
                )
            )
            await s.flush()

        requester = await make_user(s, tenant, ("manager",))
        approver = await make_user(s, tenant, ("manager",))
        requester_id, approver_id = requester.id, approver.id

        from app.core.deps import Principal

        principal = Principal(user=requester, tenant_id=tenant.id, roles=("manager",))
        approval_ids: list[uuid.UUID] = []
        for i in range(n):
            customer = await make_customer(s, tenant)
            approval = await request_action_approval(
                s,
                principal,
                tool_name="create_support_case",
                parameters={
                    "customer_id": str(customer.id),
                    "subject": f"g10 concurrency {i}",
                    "description": "تفاصيل الطلب التجريبي",
                },
                description=f"g10 concurrency {i}",
            )
            approval.status = "approved"
            approval.approver_id = approver_id
            approval.approved_at = datetime.now(UTC)
            approval_ids.append(approval.id)
        await s.commit()
    return requester_id, approver_id, approval_ids


async def _process_claimed(
    session: AsyncSession,
    dispatch: ResumeDispatch,
    *,
    worker_id: str,
    requester_id,
    tenant_id,
    processed: Counter,
    lock: asyncio.Lock,
) -> None:
    """Real approved-tool execution, then complete the outbox row.

    The execution is the production path (``execute_approved``), which is
    idempotent on the approval row and writes exactly one ``approval.executed``
    audit event per approval.
    """
    from app.agents.tool_adapters import execute_approved_tool
    from app.core.deps import Principal

    requester = await session.get(User, requester_id)
    principal = Principal(user=requester, tenant_id=tenant_id, roles=("manager",))
    await execute_approved_tool(session, principal, dispatch.approval_id)
    async with lock:
        processed[dispatch.id] += 1
    await complete_dispatch(session, dispatch.id, worker_id=worker_id)


@pytest.mark.asyncio
async def test_concurrent_inline_and_two_dispatchers_n_rows(pg_maker, test_tenant):
    """D3 acceptance: inline + 2 dispatchers over N rows -> each row exactly once.

    Also asserts the business boundary stays exactly-once: one completed
    interaction and one ``approval.executed`` audit event per approval, i.e. no
    duplicate audit entries even under concurrent resume.
    """
    from sqlalchemy import delete

    n = 6
    async with pg_maker() as s:
        # Isolate the outbox so dispatchers cannot claim unrelated rows.
        await s.execute(delete(ResumeDispatch))
        await s.commit()

    requester_id, _approver_id, approval_ids = await _seed_tool_approvals(pg_maker, test_tenant, n)

    dispatch_ids: list[uuid.UUID] = []
    async with pg_maker() as s:
        for aid in approval_ids:
            d = _row(test_tenant.id, aid, uuid.uuid4())
            s.add(d)
        await s.commit()
        dispatch_ids = list(
            (
                await s.execute(
                    select(ResumeDispatch.id).where(ResumeDispatch.approval_id.in_(approval_ids))
                )
            ).scalars()
        )
    assert len(dispatch_ids) == n

    processed: Counter = Counter()
    lock = asyncio.Lock()

    async def inline_worker():
        # Mirrors api/agents.py: claim the known row atomically, else no-op.
        for did in dispatch_ids:
            async with pg_maker() as s:
                claimed = await atomic_claim_by_id(s, dispatch_id=did, worker_id="inline")
                if claimed is None:
                    await s.commit()
                    continue
                await _process_claimed(
                    s,
                    claimed,
                    worker_id="inline",
                    requester_id=requester_id,
                    tenant_id=test_tenant.id,
                    processed=processed,
                    lock=lock,
                )

    async def dispatcher_worker(worker_id: str):
        while True:
            async with pg_maker() as s:
                rows = await claim_dispatches(s, worker_id=worker_id, limit=1)
                if not rows:
                    await s.commit()
                    return
                target = rows[0]
                await s.commit()  # commit the claim before doing work
                await _process_claimed(
                    s,
                    target,
                    worker_id=worker_id,
                    requester_id=requester_id,
                    tenant_id=test_tenant.id,
                    processed=processed,
                    lock=lock,
                )

    await asyncio.gather(
        inline_worker(),
        dispatcher_worker("dispatcher-a"),
        dispatcher_worker("dispatcher-b"),
    )

    async with pg_maker() as s:
        rows = (
            (await s.execute(select(ResumeDispatch).where(ResumeDispatch.id.in_(dispatch_ids))))
            .scalars()
            .all()
        )
        assert len(rows) == n
        assert all(r.status == DispatchStatus.COMPLETED for r in rows), [
            (str(r.id), r.status) for r in rows
        ]

        # Every row was processed exactly once (claim exclusivity).
        assert set(processed) == set(dispatch_ids)
        assert all(processed[did] == 1 for did in dispatch_ids), dict(processed)

        # Exactly one completed interaction and one execution audit per approval.
        interactions = (
            (await s.execute(select(Interaction).where(Interaction.approval_id.in_(approval_ids))))
            .scalars()
            .all()
        )
        assert len([i for i in interactions if i.status == "completed"]) == n, [
            i.status for i in interactions
        ]

        audits = (
            (
                await s.execute(
                    select(AuditEvent).where(
                        AuditEvent.action == "approval.executed",
                        AuditEvent.tenant_id == test_tenant.id,
                        AuditEvent.resource_id.in_([str(a) for a in approval_ids]),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(audits) == n, [a.resource_id for a in audits]
        assert len({a.resource_id for a in audits}) == n


@pytest.mark.asyncio
async def test_lease_expiry_reclaim_processes_exactly_once(pg_maker, test_tenant):
    """D3: a crashed claimer's lease expires; the reclaim runs the tool once.

    The crashed worker simulated a claim then died before completing. After the
    lease expires, a recovery worker reclaims and processes. Tool-level
    idempotency guarantees the business action and its audit entry happen once.
    """
    from sqlalchemy import delete

    async with pg_maker() as s:
        await s.execute(delete(ResumeDispatch))
        await s.commit()

    requester_id, _approver_id, approval_ids = await _seed_tool_approvals(pg_maker, test_tenant, 1)
    approval_id = approval_ids[0]

    async with pg_maker() as s:
        d = _row(test_tenant.id, approval_id, uuid.uuid4())
        s.add(d)
        await s.commit()
        dispatch_id = d.id

    processed: Counter = Counter()
    lock = asyncio.Lock()

    # Crashed worker claims, but never processes or completes.
    async with pg_maker() as s:
        claimed = await claim_dispatches(s, worker_id="crashed-worker", limit=1)
        assert any(r.id == dispatch_id for r in claimed)
        row = await s.get(ResumeDispatch, dispatch_id)
        row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await s.commit()

    # Recovery worker reclaims the expired lease and processes once.
    async with pg_maker() as s:
        claimed = await claim_dispatches(s, worker_id="recovery-worker", limit=1)
        assert any(r.id == dispatch_id for r in claimed)
        target = next(r for r in claimed if r.id == dispatch_id)
        assert target.worker_id == "recovery-worker"
        await s.commit()
        await _process_claimed(
            s,
            target,
            worker_id="recovery-worker",
            requester_id=requester_id,
            tenant_id=test_tenant.id,
            processed=processed,
            lock=lock,
        )

    async with pg_maker() as s:
        row = await s.get(ResumeDispatch, dispatch_id)
        assert row.status == DispatchStatus.COMPLETED
        assert processed[dispatch_id] == 1

        completed = (
            (
                await s.execute(
                    select(Interaction).where(
                        Interaction.approval_id == approval_id,
                        Interaction.status == "completed",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(completed) == 1

        audits = (
            (
                await s.execute(
                    select(AuditEvent).where(
                        AuditEvent.action == "approval.executed",
                        AuditEvent.resource_id == str(approval_id),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(audits) == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])

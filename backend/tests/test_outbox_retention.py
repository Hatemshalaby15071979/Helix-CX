"""Tests for R3/G17 outbox retention: purge COMPLETED/FAILED/CANCELLED resume_dispatches."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import Base
from app.models import Approval, Conversation, Role, User, UserRole
from app.models.resume_dispatch import DispatchStatus, ResumeDispatch
from app.services.retention import _purge_outbox_tenant, run_retention

pytestmark = pytest.mark.usefixtures("test_roles")


def test_resume_dispatch_has_no_content_payload_columns():
    """G17: completion cannot retain transcript/tool text because no such column exists."""
    columns = set(ResumeDispatch.__table__.columns.keys())
    content_columns = {"payload", "message", "content", "transcript", "tool_arguments"}
    assert columns.isdisjoint(content_columns), columns & content_columns


@pytest_asyncio.fixture
async def pg_maker():
    """A pooled PG engine for real concurrency tests."""
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("PostgreSQL required for outbox retention tests")
    engine = create_async_engine(url, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield maker
    finally:
        await engine.dispose()


async def _seed(pg_maker, tenant_id):
    """Create real approval + conversation rows so dispatch FKs are satisfied.

    Returns (approval_id, conversation_id, user_id).
    """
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
        return approval.id, conv.id, user.id


async def _seed_approval(pg_maker, tenant_id, user_id):
    """Create an extra approval row (unique constraint on tenant_id+approval_id)."""
    async with pg_maker() as s:
        approval = Approval(
            tenant_id=tenant_id,
            requester_id=user_id,
            approver_id=user_id,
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
        return approval.id


def _row(
    tenant_id,
    approval_id,
    conversation_id,
    *,
    status=DispatchStatus.PENDING,
    attempts=0,
    next_attempt_at=None,
    lease_expires_at=None,
    completed_at=None,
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
        completed_at=completed_at,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_purge_completed_dispatches(pg_maker, test_tenant):
    """Test that COMPLETED dispatches older than cutoff are purged."""
    aid, cid, uid = await _seed(pg_maker, test_tenant.id)

    # Create an old COMPLETED dispatch
    old_completed_at = datetime.now(UTC) - timedelta(days=45)
    dispatch_id_old = None
    async with pg_maker() as s:
        d = _row(
            test_tenant.id,
            aid,
            cid,
            status=DispatchStatus.COMPLETED,
            completed_at=old_completed_at,
            suffix="-old",
        )
        s.add(d)
        await s.commit()
        dispatch_id_old = d.id

    # Create a new COMPLETED dispatch (should NOT be purged) - needs separate approval
    new_completed_at = datetime.now(UTC) - timedelta(days=5)
    aid2 = await _seed_approval(pg_maker, test_tenant.id, uid)
    dispatch_id_new = None
    async with pg_maker() as s:
        d = _row(
            test_tenant.id,
            aid2,
            cid,
            status=DispatchStatus.COMPLETED,
            completed_at=new_completed_at,
            suffix="-new",
        )
        s.add(d)
        await s.commit()
        dispatch_id_new = d.id

    # Run purge with 30-day cutoff
    async with pg_maker() as s:
        deleted = await _purge_outbox_tenant(
            s,
            tenant_id=test_tenant.id,
            cutoff=datetime.now(UTC) - timedelta(days=30),
            batch_size=100,
        )

    assert deleted == 1

    # Verify old dispatch is gone, new dispatch remains
    async with pg_maker() as s:
        old_row = await s.get(ResumeDispatch, dispatch_id_old)
        new_row = await s.get(ResumeDispatch, dispatch_id_new)
        assert old_row is None, "Old COMPLETED dispatch should be purged"
        assert new_row is not None, "New COMPLETED dispatch should remain"
        assert new_row.status == DispatchStatus.COMPLETED


@pytest.mark.asyncio
async def test_purge_failed_dispatches(pg_maker, test_tenant):
    """Test that FAILED dispatches older than cutoff are purged."""
    aid, cid, _ = await _seed(pg_maker, test_tenant.id)

    old_failed_at = datetime.now(UTC) - timedelta(days=45)
    dispatch_id = None
    async with pg_maker() as s:
        d = _row(
            test_tenant.id,
            aid,
            cid,
            status=DispatchStatus.FAILED,
            completed_at=old_failed_at,
            suffix="-failed",
        )
        s.add(d)
        await s.commit()
        dispatch_id = d.id

    async with pg_maker() as s:
        deleted = await _purge_outbox_tenant(
            s,
            tenant_id=test_tenant.id,
            cutoff=datetime.now(UTC) - timedelta(days=30),
            batch_size=100,
        )

    assert deleted == 1

    async with pg_maker() as s:
        row = await s.get(ResumeDispatch, dispatch_id)
        assert row is None, "FAILED dispatch should be purged"


@pytest.mark.asyncio
async def test_purge_cancelled_dispatches(pg_maker, test_tenant):
    """Test that CANCELLED dispatches older than cutoff are purged."""
    aid, cid, _ = await _seed(pg_maker, test_tenant.id)

    old_cancelled_at = datetime.now(UTC) - timedelta(days=45)
    dispatch_id = None
    async with pg_maker() as s:
        d = _row(
            test_tenant.id,
            aid,
            cid,
            status=DispatchStatus.CANCELLED,
            completed_at=old_cancelled_at,
            suffix="-cancelled",
        )
        s.add(d)
        await s.commit()
        dispatch_id = d.id

    async with pg_maker() as s:
        deleted = await _purge_outbox_tenant(
            s,
            tenant_id=test_tenant.id,
            cutoff=datetime.now(UTC) - timedelta(days=30),
            batch_size=100,
        )

    assert deleted == 1

    async with pg_maker() as s:
        row = await s.get(ResumeDispatch, dispatch_id)
        assert row is None, "CANCELLED dispatch should be purged"


@pytest.mark.asyncio
async def test_purge_skips_non_terminal(pg_maker, test_tenant):
    """Test that PENDING, CLAIMED, PROCESSING, RETRY are NOT purged."""
    aid, cid, uid = await _seed(pg_maker, test_tenant.id)

    old_time = datetime.now(UTC) - timedelta(days=45)
    dispatch_ids = []
    for i, status in enumerate(
        [
            DispatchStatus.PENDING,
            DispatchStatus.CLAIMED,
            DispatchStatus.PROCESSING,
            DispatchStatus.RETRY,
        ]
    ):
        # Each dispatch needs its own approval due to unique constraint
        if i == 0:
            approval_id = aid
        else:
            approval_id = await _seed_approval(pg_maker, test_tenant.id, uid)
        async with pg_maker() as s:
            d = _row(
                test_tenant.id,
                approval_id,
                cid,
                status=status,
                completed_at=old_time if status in DispatchStatus.TERMINAL else None,
                suffix=f"-{status}",
            )
            s.add(d)
            await s.commit()
            dispatch_ids.append(d.id)

    async with pg_maker() as s:
        deleted = await _purge_outbox_tenant(
            s,
            tenant_id=test_tenant.id,
            cutoff=datetime.now(UTC) - timedelta(days=30),
            batch_size=100,
        )

    assert deleted == 0, "Non-terminal dispatches should not be purged"

    # Verify all still exist
    async with pg_maker() as s:
        for did in dispatch_ids:
            row = await s.get(ResumeDispatch, did)
            assert row is not None, f"Non-terminal dispatch {did} should not be purged"


@pytest.mark.asyncio
async def test_purge_respects_tenant_isolation(pg_maker, test_tenant):
    """Test that purge only affects the specified tenant."""
    import uuid

    from app.models import Tenant

    # Create a second tenant (domain field, not slug) with a unique domain.
    async with pg_maker() as s:
        tenant2 = Tenant(name="tenant-2", domain=f"tenant-2-{uuid.uuid4().hex[:8]}", is_active=True)
        s.add(tenant2)
        await s.flush()
        await s.commit()
        tenant2_id = tenant2.id

    aid1, cid1, uid1 = await _seed(pg_maker, test_tenant.id)
    aid2, cid2, uid2 = await _seed(pg_maker, tenant2_id)

    old_time = datetime.now(UTC) - timedelta(days=45)

    # Create old COMPLETED dispatch for tenant 1
    dispatch_id_1 = None
    async with pg_maker() as s:
        d = _row(
            test_tenant.id,
            aid1,
            cid1,
            status=DispatchStatus.COMPLETED,
            completed_at=old_time,
            suffix="-t1",
        )
        s.add(d)
        await s.commit()
        dispatch_id_1 = d.id

    # Create old COMPLETED dispatch for tenant 2
    dispatch_id_2 = None
    async with pg_maker() as s:
        d = _row(
            tenant2_id,
            aid2,
            cid2,
            status=DispatchStatus.COMPLETED,
            completed_at=old_time,
            suffix="-t2",
        )
        s.add(d)
        await s.commit()
        dispatch_id_2 = d.id

    # Purge only tenant 1
    async with pg_maker() as s:
        deleted = await _purge_outbox_tenant(
            s,
            tenant_id=test_tenant.id,
            cutoff=datetime.now(UTC) - timedelta(days=30),
            batch_size=100,
        )

    assert deleted == 1

    # Tenant 1's dispatch should be gone, tenant 2's should remain
    async with pg_maker() as s:
        row1 = await s.get(ResumeDispatch, dispatch_id_1)
        row2 = await s.get(ResumeDispatch, dispatch_id_2)
        assert row1 is None, "Tenant 1's old dispatch should be purged"
        assert row2 is not None, "Tenant 2's old dispatch should NOT be purged (tenant isolation)"


@pytest.mark.asyncio
async def test_purge_batch_processing(pg_maker, test_tenant):
    """Test that purge processes in batches correctly."""
    aid, cid, uid = await _seed(pg_maker, test_tenant.id)

    old_time = datetime.now(UTC) - timedelta(days=45)
    # Create 10 old COMPLETED dispatches - each needs its own approval
    dispatch_ids = []
    approval_id = aid
    for i in range(10):
        if i > 0:
            approval_id = await _seed_approval(pg_maker, test_tenant.id, uid)
        async with pg_maker() as s:
            d = _row(
                test_tenant.id,
                approval_id,
                cid,
                status=DispatchStatus.COMPLETED,
                completed_at=old_time,
                suffix=f"-batch-{i}",
            )
            s.add(d)
            await s.commit()
            dispatch_ids.append(d.id)

    # Purge with batch_size=3 (should take 4 batches: 3+3+3+1)
    async with pg_maker() as s:
        deleted = await _purge_outbox_tenant(
            s,
            tenant_id=test_tenant.id,
            cutoff=datetime.now(UTC) - timedelta(days=30),
            batch_size=3,
        )

    assert deleted == 10

    async with pg_maker() as s:
        for did in dispatch_ids:
            row = await s.get(ResumeDispatch, did)
            assert row is None, f"Dispatch {did} should be purged"


@pytest.mark.asyncio
async def test_run_retention_includes_outbox(pg_maker, test_tenant):
    """Integration test: run_retention purges outbox alongside voice/chat."""
    # Clean up any existing old dispatches across all tenants first
    async with pg_maker() as s:
        from sqlalchemy import delete

        from app.models.resume_dispatch import DispatchStatus

        await s.execute(
            delete(ResumeDispatch).where(
                ResumeDispatch.status.in_(
                    [DispatchStatus.COMPLETED, DispatchStatus.FAILED, DispatchStatus.CANCELLED]
                ),
                ResumeDispatch.completed_at < datetime.now(UTC) - timedelta(days=30),
            )
        )
        await s.commit()

    aid, cid, _ = await _seed(pg_maker, test_tenant.id)

    old_time = datetime.now(UTC) - timedelta(days=45)
    # Create old COMPLETED dispatch
    dispatch_id = None
    async with pg_maker() as s:
        d = _row(
            test_tenant.id,
            aid,
            cid,
            status=DispatchStatus.COMPLETED,
            completed_at=old_time,
            suffix="-run",
        )
        s.add(d)
        await s.commit()
        dispatch_id = d.id

    # Run retention with outbox_days=30
    report = await run_retention(
        session_factory=pg_maker,
        now=datetime.now(UTC),
        retention_days=30,  # voice
        chat_retention_days=90,  # chat
        outbox_retention_days=30,
        batch_size=100,
        acquire_lock=False,
        worker_id="test-worker",
    )

    assert report.outbox_dispatches_deleted == 1

    # Verify dispatch was purged
    async with pg_maker() as s:
        row = await s.get(ResumeDispatch, dispatch_id)
        assert row is None


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])

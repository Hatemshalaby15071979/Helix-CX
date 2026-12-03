"""Durable resume-dispatch service (transactional outbox).

Approval decisions are committed together with a ``resume_dispatches`` row.
Workers atomically claim pending or lease-expired events using PostgreSQL
``FOR UPDATE SKIP LOCKED``, resume the graph from persisted trusted identity,
and record completion. Failures move the event to RETRY with bounded backoff
and a terminal FAILED state. No in-memory locks are used for coordination.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.resume_dispatch import DispatchStatus, ResumeDispatch

logger = logging.getLogger(__name__)

DEFAULT_LEASE_SECONDS = 60
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_BACKOFF_SECONDS = 5


def dispatch_key(approval_id, turn_index: int) -> str:
    """Stable idempotency key: one resume per (approval, turn)."""
    return f"resume:{approval_id}:{turn_index}"


async def enqueue_dispatch(
    session: AsyncSession,
    *,
    tenant_id,
    approval_id,
    conversation_id,
    turn_index: int,
    execution_thread: str,
) -> ResumeDispatch:
    """Create (or return) the durable dispatch for one approval decision.

    Call inside the SAME transaction as the approval decision so both commit
    atomically. A unique idempotency key suppresses duplicate submissions.
    """
    key = dispatch_key(approval_id, turn_index)
    existing = (
        await session.execute(select(ResumeDispatch).where(ResumeDispatch.idempotency_key == key))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    now = datetime.now(UTC)
    dispatch = ResumeDispatch(
        tenant_id=tenant_id,
        approval_id=approval_id,
        conversation_id=conversation_id,
        turn_index=turn_index,
        execution_thread=execution_thread,
        idempotency_key=key,
        status=DispatchStatus.PENDING,
        attempts=0,
        next_attempt_at=now,
        created_at=now,
        updated_at=now,
    )
    session.add(dispatch)
    await session.flush()
    return dispatch


async def claim_dispatches(
    session: AsyncSession,
    *,
    worker_id: str,
    limit: int = 1,
    now: datetime | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> list[ResumeDispatch]:
    """Atomically claim claimable events with row locking.

    Claimable = PENDING/RETRY due now, or CLAIMED/PROCESSING whose lease expired
    (worker crash recovery). ``SKIP LOCKED`` prevents two workers claiming the
    same row. The caller must commit the session after this call.
    """
    now = now or datetime.now(UTC)
    eligible = or_(
        and_(
            ResumeDispatch.status.in_(DispatchStatus.CLAIMABLE),
            ResumeDispatch.next_attempt_at <= now,
        ),
        and_(
            ResumeDispatch.status.in_((DispatchStatus.CLAIMED, DispatchStatus.PROCESSING)),
            ResumeDispatch.lease_expires_at < now,
        ),
    )
    rows = (
        (
            await session.execute(
                select(ResumeDispatch)
                .where(eligible)
                .order_by(ResumeDispatch.created_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.status = DispatchStatus.CLAIMED
        row.worker_id = worker_id
        row.lease_expires_at = now + timedelta(seconds=lease_seconds)
        row.attempts += 1
        row.updated_at = now
    if rows:
        await session.flush()
    return rows


async def atomic_claim_by_id(
    session: AsyncSession,
    *,
    dispatch_id,
    worker_id: str,
    now: datetime | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> ResumeDispatch | None:
    """Atomically claim a specific dispatch by ID using UPDATE ... RETURNING.

    Used by the inline API path to claim a row it just created/knows about,
    preventing the dispatcher from also picking it up. Returns the claimed row
    or None if already claimed/completed/cancelled.
    """
    now = now or datetime.now(UTC)
    # Use raw SQL for atomic UPDATE ... RETURNING (PostgreSQL-specific)
    from sqlalchemy import text

    result = await session.execute(
        text(
            """
            UPDATE resume_dispatches
            SET status = :claimed_status,
                worker_id = :worker_id,
                lease_expires_at = :lease_expires_at,
                attempts = attempts + 1,
                updated_at = :now
            WHERE id = :dispatch_id
              AND status IN (:pending, :retry)
            RETURNING id, tenant_id, approval_id, conversation_id, turn_index,
                      execution_thread, idempotency_key, status, attempts,
                      next_attempt_at, lease_expires_at, worker_id,
                      last_error_code, created_at, updated_at, completed_at
            """
        ),
        {
            "claimed_status": DispatchStatus.CLAIMED,
            "worker_id": worker_id,
            "lease_expires_at": now + timedelta(seconds=lease_seconds),
            "now": now,
            "dispatch_id": str(dispatch_id),
            "pending": DispatchStatus.PENDING,
            "retry": DispatchStatus.RETRY,
        },
    )
    row = result.mappings().first()
    if row:
        # Convert to ResumeDispatch object
        return ResumeDispatch(**dict(row))
    return None


async def complete_dispatch(session: AsyncSession, dispatch_id, *, worker_id: str) -> None:
    row = await session.get(ResumeDispatch, dispatch_id)
    # An inline API resume processes the event it just committed without a
    # separate claim; allow completion when unclaimed, otherwise require the
    # claiming worker to match.
    if row is None or (row.worker_id is not None and row.worker_id != worker_id):
        return
    now = datetime.now(UTC)
    row.status = DispatchStatus.COMPLETED
    row.completed_at = now
    row.updated_at = now
    row.lease_expires_at = None
    await session.commit()


async def fail_dispatch(
    session: AsyncSession,
    dispatch_id,
    *,
    worker_id: str,
    error_code: str,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    backoff_seconds: int = DEFAULT_BACKOFF_SECONDS,
    now: datetime | None = None,
) -> None:
    """Move a failed event to RETRY (bounded backoff) or terminal FAILED."""
    row = await session.get(ResumeDispatch, dispatch_id)
    if row is None or row.worker_id != worker_id:
        return
    now = now or datetime.now(UTC)
    row.last_error_code = error_code[:100]
    row.updated_at = now
    row.lease_expires_at = None
    if row.attempts >= max_attempts:
        row.status = DispatchStatus.FAILED
    else:
        row.status = DispatchStatus.RETRY
        row.next_attempt_at = now + timedelta(seconds=backoff_seconds * (2 ** (row.attempts - 1)))
    await session.commit()


async def cancel_dispatches_for_approval(session: AsyncSession, approval_id) -> None:
    """Cancel any in-flight dispatch for a rejected/expired approval."""
    rows = (
        (
            await session.execute(
                select(ResumeDispatch).where(
                    ResumeDispatch.approval_id == approval_id,
                    ResumeDispatch.status.notin_(DispatchStatus.TERMINAL),
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.status = DispatchStatus.CANCELLED
        row.updated_at = datetime.now(UTC)
        row.lease_expires_at = None
    if rows:
        await session.commit()


async def process_dispatch(
    session_factory,
    dispatch_id,
    *,
    worker_id: str,
    resume_fn: Callable[[AsyncSession, ResumeDispatch], Awaitable[Any]],
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> str:
    """Claim-by-id helper used by the worker and by tests.

    ``resume_fn`` performs the actual trusted graph resume. Exceptions are
    converted to a stable error code; raw messages never reach users.
    """
    async with session_factory() as session:
        rows = await claim_dispatches(session, worker_id=worker_id, limit=1)
        target = next((r for r in rows if r.id == dispatch_id), None)
        if target is None:
            await session.commit()
            return "not_claimed"
        try:
            await resume_fn(session, target)
        except Exception as exc:  # noqa: BLE001 - stable code only
            code = type(exc).__name__
            await fail_dispatch(
                session, target.id, worker_id=worker_id, error_code=code, max_attempts=max_attempts
            )
            return "failed"
        await complete_dispatch(session, target.id, worker_id=worker_id)
        return "completed"


async def dispatcher_loop(
    session_factory,
    *,
    worker_id: str,
    resume_fn: Callable[[AsyncSession, ResumeDispatch], Awaitable[Any]],
    poll_seconds: float = 1.0,
    stop: asyncio.Event | None = None,
) -> None:
    """Continuously claim and process events until ``stop`` is set."""
    while stop is None or not stop.is_set():
        try:
            async with session_factory() as session:
                claimed = await claim_dispatches(session, worker_id=worker_id, limit=5)
                await session.commit()
            for dispatch in claimed:
                await process_dispatch(
                    session_factory, dispatch.id, worker_id=worker_id, resume_fn=resume_fn
                )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - keep the worker alive
            logger.exception("resume dispatcher cycle failed")
        if stop is not None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
            except TimeoutError:
                pass
        else:
            await asyncio.sleep(poll_seconds)

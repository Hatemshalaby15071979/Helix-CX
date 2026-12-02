"""Voice transcript retention worker (G7).

One-shot, multi-instance-safe purge of old voice data. Every delete runs
inside a per-tenant RLS context established with the documented HMAC token
mechanism; no BYPASSRLS and no direct cross-tenant query is used. Tenant ids
come from ``app.retention_tenant_ids()`` (SECURITY DEFINER, owned by postgres).

Run once with ``python -m app.services.retention`` from an owner-provisioned job,
or ``--loop`` (R1-D) to run repeatedly with jitter; clean SIGTERM exit; advisory
lock. The advisory lock makes concurrent workers a no-op rather than a race.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
from sqlalchemy import and_, bindparam, delete, exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.db import AsyncSessionLocal
from app.db.tenant_context import reset_tenant_context, set_tenant_context
from app.models import (
    AudioArtifactState,
    Message,
    RetentionRun,
    RetentionRunStatus,
    RetentionRunTenant,
    Tenant,
    VoiceAudioArtifact,
    VoiceSession,
    VoiceSessionStatus,
)
from app.voice.audio_store import unlink_artifact

logger = logging.getLogger(__name__)

# Stable 64-bit signed key shared by every worker of this deployment.
LOCK_KEY = int.from_bytes(hashlib.sha256(b"helix:voice-retention").digest()[:8], "big", signed=True)
BATCH_SIZE = 500
CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")
COUNTERS = (
    "sessions_deleted",
    "messages_deleted",
    "checkpoints_deleted",
    "audio_files_deleted",
    "failures",
)


@dataclass
class _Counts:
    sessions_deleted: int = 0
    messages_deleted: int = 0
    checkpoints_deleted: int = 0
    audio_files_deleted: int = 0
    failures: int = 0

    def as_dict(self) -> dict[str, int]:
        return {name: getattr(self, name) for name in COUNTERS}


@dataclass
class RetentionReport:
    status: str
    retention_days: int
    run_id: uuid.UUID | None = None
    tenants: int = 0
    cutoff: datetime | None = None
    sessions_deleted: int = 0
    messages_deleted: int = 0
    checkpoints_deleted: int = 0
    audio_files_deleted: int = 0
    failures: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _psycopg_dsn(url: str) -> str | None:
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql://", 1)
    if url.startswith("postgresql://"):
        return url
    return None


@asynccontextmanager
async def _advisory_lock(emit: Callable[[str], None]) -> AsyncIterator[bool]:
    """Hold a session-level advisory lock for the whole run."""
    dsn = _psycopg_dsn(settings.DATABASE_URL)
    if dsn is None:
        emit("[retention] no PostgreSQL URL; distributed lock not available")
        yield True
        return

    acquired = False
    conn = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
    try:
        row = await conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,))
        acquired = bool((await row.fetchone())[0])
        if not acquired:
            emit("[retention] skipped: another worker holds the retention lock")
        yield acquired
    finally:
        if acquired:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        await conn.close()


async def _tenant_ids(session: AsyncSession) -> list[uuid.UUID]:
    """Enumerate tenants without granting direct SELECT on public.tenants."""
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        rows = await session.execute(text("SELECT id FROM app.retention_tenant_ids()"))
    else:
        rows = await session.execute(select(Tenant.id))
    return list(rows.scalars().all())


async def _has_checkpoint_tables(session: AsyncSession) -> bool:
    """LangGraph owns these tables; only purge them when they are installed."""
    dialect = session.bind.dialect.name if session.bind is not None else "unknown"
    if dialect == "postgresql":
        exists_row = await session.execute(text("SELECT to_regclass('checkpoints') IS NOT NULL"))
    elif dialect == "sqlite":
        exists_row = await session.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='checkpoints'")
        )
    else:
        return False
    return bool(exists_row.scalar())


async def _delete_ids(session: AsyncSession, model: Any, ids: list[uuid.UUID]) -> int:
    if not ids:
        return 0
    result = await session.execute(delete(model).where(model.id.in_(ids)))
    return int(result.rowcount or 0)


async def _delete_voice_messages(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    conversation_ids: set[uuid.UUID],
    cutoff: datetime,
    batch_size: int,
) -> int:
    deleted = 0
    if not conversation_ids:
        return deleted
    while True:
        ids = (
            (
                await session.execute(
                    select(Message.id)
                    .where(
                        Message.conversation_id.in_(conversation_ids),
                        Message.timestamp < cutoff,
                        or_(Message.channel == "voice", Message.is_transcribed.is_(True)),
                    )
                    .limit(batch_size)
                )
            )
            .scalars()
            .all()
        )
        if not ids:
            return deleted
        deleted += await _delete_ids(session, Message, list(ids))


async def _eligible_sessions(
    session: AsyncSession, *, tenant_id: uuid.UUID, cutoff: datetime, batch_size: int
) -> list[VoiceSession]:
    other = aliased(VoiceSession)
    # A conversation with any newer session still owns the shared thread
    # namespace; leave all of its checkpoints alone rather than purge recent
    # transcript by accident.
    recent_sibling = exists(
        select(other.id).where(
            other.tenant_id == tenant_id,
            other.conversation_id == VoiceSession.conversation_id,
            other.last_activity_at >= cutoff,
        )
    )
    rows = await session.execute(
        select(VoiceSession)
        .where(
            VoiceSession.tenant_id == tenant_id,
            VoiceSession.status.in_(VoiceSessionStatus.TERMINAL),
            func.coalesce(VoiceSession.completed_at, VoiceSession.last_activity_at) < cutoff,
            ~recent_sibling,
        )
        .limit(batch_size)
    )
    return list(rows.scalars().all())


async def _eligible_artifacts(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    cutoff: datetime,
    session_ids: set[uuid.UUID],
    batch_size: int,
    attempted: set[uuid.UUID],
) -> list[VoiceAudioArtifact]:
    states = (AudioArtifactState.PENDING, AudioArtifactState.READY, AudioArtifactState.DELETING)
    clause = and_(
        VoiceAudioArtifact.tenant_id == tenant_id,
        VoiceAudioArtifact.state.in_(states),
    )
    by_age = and_(clause, VoiceAudioArtifact.created_at < cutoff)
    condition = (
        or_(by_age, and_(clause, VoiceAudioArtifact.session_id.in_(session_ids)))
        if session_ids
        else by_age
    )
    if attempted:
        condition = and_(condition, VoiceAudioArtifact.id.not_in(attempted))
    rows = await session.execute(select(VoiceAudioArtifact).where(condition).limit(batch_size))
    return list(rows.scalars().all())


async def _purge_tenant(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    cutoff: datetime,
    batch_size: int,
    audio_root: str | None,
) -> _Counts:
    counts = _Counts()
    attempted: set[uuid.UUID] = set()
    while True:
        await set_tenant_context(session, str(tenant_id))
        sessions = await _eligible_sessions(
            session, tenant_id=tenant_id, cutoff=cutoff, batch_size=batch_size
        )
        session_ids = {row.id for row in sessions}
        conversation_ids = {row.conversation_id for row in sessions}
        thread_ids = {
            f"agent-{tenant_id}-{row.conversation_id}-t{turn}"
            for row in sessions
            for turn in range(row.current_turn + 1)
        }
        artifacts = await _eligible_artifacts(
            session,
            tenant_id=tenant_id,
            cutoff=cutoff,
            session_ids=session_ids,
            batch_size=batch_size,
            attempted=attempted,
        )
        if not sessions and not artifacts:
            await session.commit()
            return counts

        counts.messages_deleted += await _delete_voice_messages(
            session,
            tenant_id=tenant_id,
            conversation_ids=conversation_ids,
            cutoff=cutoff,
            batch_size=batch_size,
        )

        if thread_ids and await _has_checkpoint_tables(session):
            for table in CHECKPOINT_TABLES:
                # LangGraph checkpoint tables hold no explicit tenant_id;
                # isolation relies on tenant-scoped thread_ids
                # (`agent-{tenant_id}-{conversation_id}-t{turn}`) + RLS on
                # `checkpoints.thread_id`. See docs/closure/transcript_inventory.md.
                stmt = text(f"DELETE FROM {table} WHERE thread_id IN :tids").bindparams(
                    bindparam("tids", expanding=True)
                )
                result = await session.execute(stmt, {"tids": sorted(thread_ids)})
                counts.checkpoints_deleted += int(result.rowcount or 0)

        pending_unlink: list[tuple[uuid.UUID, str]] = []
        for artifact in artifacts:
            pending_unlink.append((artifact.id, artifact.storage_key))
            artifact.state = AudioArtifactState.DELETING
            attempted.add(artifact.id)

        counts.sessions_deleted += await _delete_ids(session, VoiceSession, sorted(session_ids))
        await session.commit()

        removed: list[uuid.UUID] = []
        failed: list[uuid.UUID] = []
        for artifact_id, storage_key in pending_unlink:
            try:
                await asyncio.to_thread(unlink_artifact, audio_root, storage_key)
            except (OSError, ValueError):
                # OSError covers a missing/unwritable file; ValueError covers a
                # malformed or escaping key or a misconfigured storage root.
                # Both are auditable and retried on the next run, never fatal.
                failed.append(artifact_id)
                counts.failures += 1
            else:
                removed.append(artifact_id)
                counts.audio_files_deleted += 1

        if removed or failed:
            await set_tenant_context(session, str(tenant_id))
            if removed:
                await session.execute(
                    delete(VoiceAudioArtifact).where(VoiceAudioArtifact.id.in_(removed))
                )
            for artifact_id in failed:
                await session.execute(
                    VoiceAudioArtifact.__table__.update()
                    .where(VoiceAudioArtifact.id == artifact_id)
                    .values(state=AudioArtifactState.READY, error_code="unlink_failed")
                )
            await session.commit()


async def _upsert_run(
    session: AsyncSession,
    *,
    window_start: datetime,
    cutoff: datetime,
    days: int,
    worker_id: str,
) -> RetentionRun:
    row = (
        await session.execute(select(RetentionRun).where(RetentionRun.window_start == window_start))
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if row is None:
        row = RetentionRun(
            window_start=window_start,
            cutoff=cutoff,
            retention_days=days,
            status=RetentionRunStatus.RUNNING,
            worker_id=worker_id,
            started_at=now,
        )
        session.add(row)
    else:
        row.cutoff = cutoff
        row.retention_days = days
        row.status = RetentionRunStatus.RUNNING
        row.worker_id = worker_id
        row.started_at = now
        row.finished_at = None
        for name in COUNTERS:
            setattr(row, name, 0)
    await session.commit()
    return row


async def _run(
    *,
    session_factory: Callable[..., AsyncSession],
    now: datetime,
    days: int,
    audio_root: str | None,
    worker_id: str,
    emit: Callable[[str], None],
    batch_size: int,
) -> RetentionReport:
    window_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff = now - timedelta(days=days)
    totals = _Counts()
    async with session_factory() as session:
        run = await _upsert_run(
            session,
            window_start=window_start,
            cutoff=cutoff,
            days=days,
            worker_id=worker_id,
        )
        tenant_ids = await _tenant_ids(session)
        for tenant_id in tenant_ids:
            counts = await _purge_tenant(
                session,
                tenant_id=tenant_id,
                cutoff=cutoff,
                batch_size=batch_size,
                audio_root=audio_root,
            )
            for name in COUNTERS:
                setattr(totals, name, getattr(totals, name) + getattr(counts, name))
            await set_tenant_context(session, str(tenant_id))
            session.add(
                RetentionRunTenant(
                    run_id=run.id,
                    tenant_id=tenant_id,
                    finished_at=datetime.now(UTC),
                    **counts.as_dict(),
                )
            )
            await session.commit()
            await reset_tenant_context(session)

        run.status = (
            RetentionRunStatus.COMPLETED if totals.failures == 0 else RetentionRunStatus.PARTIAL
        )
        run.finished_at = datetime.now(UTC)
        for name in COUNTERS:
            setattr(run, name, getattr(totals, name))
        await session.commit()
        emit(f"[retention] run {run.id} {run.status}: {totals.as_dict()}")

    return RetentionReport(
        status=run.status,
        retention_days=days,
        run_id=run.id,
        tenants=len(tenant_ids),
        cutoff=cutoff,
        **totals.as_dict(),
    )


async def run_retention(
    *,
    session_factory: Callable[..., AsyncSession] = AsyncSessionLocal,
    now: datetime | None = None,
    batch_size: int = BATCH_SIZE,
    retention_days: int | None = None,
    audio_root: str | None = None,
    worker_id: str | None = None,
    emit: Callable[[str], None] = logger.info,
    acquire_lock: bool = True,
) -> RetentionReport:
    """Purge expired voice data; return a report even when skipped/disabled."""
    days = settings.VOICE_TRANSCRIPT_RETENTION_DAYS if retention_days is None else retention_days
    if days == 0:
        waiver = settings.RETENTION_WAIVER_REASON.strip()
        if not waiver:
            raise ValueError(
                "retention days must be >=1, or 0 with a non-empty "
                "RETENTION_WAIVER_REASON (reason is logged at startup)"
            )
        emit(f"[retention] VOICE_TRANSCRIPT_RETENTION_DAYS=0 with waiver: {waiver}")
        emit("[retention] automatic purge disabled")
        return RetentionReport(status="disabled", retention_days=0)
    if days < 1:
        raise ValueError(
            f"retention days must be >=1, got {days}; or 0 with a non-empty RETENTION_WAIVER_REASON"
        )

    root = audio_root if audio_root is not None else (settings.voice_audio_root() or None)

    async def _execute() -> RetentionReport:
        return await _run(
            session_factory=session_factory,
            now=now or datetime.now(UTC),
            days=days,
            audio_root=root,
            worker_id=worker_id or f"helix-{uuid.uuid4().hex[:8]}",
            emit=emit,
            batch_size=batch_size,
        )

    if not acquire_lock:
        return await _execute()
    async with _advisory_lock(emit) as acquired:
        if not acquired:
            return RetentionReport(status="skipped", retention_days=days)
        return await _execute()


async def _cli() -> None:
    # R1-D: `--loop` runs the purge repeatedly with jitter; one-shot default.
    loop = _loop_requested()
    interval = _loop_interval_seconds()

    if not loop:
        await _run_once_and_exit()
        return

    stop = asyncio.Event()
    _install_signal_handlers(stop, asyncio.get_running_loop())
    print(f"[retention] loop mode: interval={interval}s jitter=+/-10%", flush=True)
    try:
        while not stop.is_set():
            await _run_once_and_exit(exit_on_partial=False)
            # Jittered sleep; a signal during sleep wakes immediately.
            try:
                await asyncio.wait_for(stop.wait(), timeout=_jittered(interval))
            except TimeoutError:
                pass
    finally:
        print("[retention] SIGTERM received; exiting loop cleanly", flush=True)


async def _run_once_and_exit(*, exit_on_partial: bool = True) -> None:
    report = await run_retention(emit=print)
    print(json.dumps(report.as_dict(), default=str), flush=True)
    _write_heartbeat(report)
    # A scheduler must be able to notice a run that deleted less than it
    # should have: partial runs exit non-zero instead of relying on log parsing.
    if exit_on_partial and report.status == RetentionRunStatus.PARTIAL:
        raise SystemExit(1)


def _loop_requested() -> bool:
    import sys

    argv = sys.argv[1:]
    env_loop = os.environ.get("RETENTION_LOOP", "").strip().lower() in {"1", "true", "yes"}
    return env_loop or any(a in {"--loop", "-l"} for a in argv)


def _loop_interval_seconds() -> int:
    raw = os.environ.get("RETENTION_LOOP_INTERVAL_SECONDS", "3600").strip()
    try:
        value = int(raw)
    except ValueError:
        value = 3600
    return max(1, value)


def _jittered(interval: int) -> float:
    # +/-10% jitter to avoid thundering herd across workers.
    spread = interval * 0.10
    return max(1.0, interval + random.uniform(-spread, spread))


def _install_signal_handlers(stop: asyncio.Event, loop: asyncio.AbstractEventLoop) -> None:
    import signal

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            # Platforms without add_signal_handler: fall back to signal module.
            signal.signal(sig, lambda *_a, **_k: loop.call_soon_threadsafe(stop.set))


def _write_heartbeat(report: RetentionReport) -> None:
    """Liveness signal for the retention loop; file under CWD unless configured."""
    import time

    path = os.environ.get("RETENTION_HEARTBEAT_FILE", "").strip()
    if not path:
        return
    try:
        Path(path).write_text(
            json.dumps(
                {
                    "last_successful_run": time.time(),
                    "status": str(report.status),
                    "retention_days": report.retention_days,
                }
            ),
            encoding="utf-8",
        )
    except OSError:
        pass


if __name__ == "__main__":  # pragma: no cover - exercised via the CLI in CI
    asyncio.run(_cli())

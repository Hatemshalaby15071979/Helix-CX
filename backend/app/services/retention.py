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
import re
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
from sqlalchemy import and_, bindparam, delete, exists, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.db import AsyncSessionLocal
from app.db.tenant_context import reset_tenant_context, set_tenant_context
from app.models import (
    Approval,
    AudioArtifactState,
    AuditEvent,
    Conversation,
    DispatchStatus,
    Interaction,
    Message,
    ResumeDispatch,
    RetentionRun,
    RetentionRunStatus,
    RetentionRunTenant,
    SupportCase,
    Tenant,
    VoiceAudioArtifact,
    VoiceConnectionTicket,
    VoiceSession,
    VoiceSessionStatus,
)
from app.models.approval import ApprovalStatus
from app.models.interaction import InteractionStatus
from app.services.audit import record_event
from app.voice.audio_store import unlink_artifact

logger = logging.getLogger(__name__)

# Stable 64-bit signed key shared by every worker of this deployment.
LOCK_KEY = int.from_bytes(hashlib.sha256(b"helix:voice-retention").digest()[:8], "big", signed=True)
BATCH_SIZE = 500
CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")
# R9-C/G22: fixed marker for text columns; JSON columns are set to NULL.
REDACTION_MARKER = "[REDACTED]"
APPROVAL_SCRUB_STATUSES = (
    ApprovalStatus.APPROVED,
    ApprovalStatus.REJECTED,
    ApprovalStatus.EXPIRED,
)
# Kept only when the value is a plain identifier/count/status/window token.
AUDIT_SCRUB_ALLOWED_KEYS = frozenset(
    {
        "id",
        "ids",
        "tenant_id",
        "run_id",
        "approval_id",
        "interaction_id",
        "conversation_id",
        "count",
        "counts",
        "status",
        "window_days",
        "window_start",
        "cutoff",
        "failures",
    }
)
COUNTERS = (
    "sessions_deleted",
    "messages_deleted",
    "checkpoints_deleted",
    "audio_files_deleted",
    "outbox_dispatches_deleted",
    "failures",
)


@dataclass
class _Counts:
    sessions_deleted: int = 0
    messages_deleted: int = 0
    checkpoints_deleted: int = 0
    audio_files_deleted: int = 0
    outbox_dispatches_deleted: int = 0
    failures: int = 0

    def as_dict(self) -> dict[str, int]:
        return {name: getattr(self, name) for name in COUNTERS}


@dataclass
class _ChatCounts:
    """Chat purge totals. Persisted counters are merged into ``_Counts``;
    conversation deletions are reported/audited but have no run-table column.
    """

    messages_deleted: int = 0
    conversations_deleted: int = 0
    checkpoints_deleted: int = 0
    failures: int = 0


@dataclass
class _ScrubCounts:
    approvals_scrubbed: int = 0
    interactions_scrubbed: int = 0
    failures: int = 0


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
    outbox_dispatches_deleted: int = 0
    failures: int = 0
    chat_messages_deleted: int = 0
    conversations_deleted: int = 0
    approvals_scrubbed: int = 0
    interactions_scrubbed: int = 0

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


async def _protected_conversation_ids(
    session: AsyncSession, tenant_id: uuid.UUID
) -> set[uuid.UUID]:
    """Conversations an in-flight approval or outbox row still depends on.

    Deleting one would orphan a resume that has already been committed, so the
    chat purge leaves both the conversation and its messages untouched. The
    queries are tenant-scoped and run under the caller's RLS context.
    """
    protected: set[uuid.UUID] = set()
    approval_rows = await session.execute(
        select(Approval.conversation_id).where(
            Approval.tenant_id == tenant_id,
            Approval.conversation_id.is_not(None),
            Approval.status == ApprovalStatus.PENDING,
        )
    )
    protected.update(row for row in approval_rows.scalars().all() if row is not None)
    dispatch_rows = await session.execute(
        select(ResumeDispatch.conversation_id).where(
            ResumeDispatch.tenant_id == tenant_id,
            ResumeDispatch.status.notin_(DispatchStatus.TERMINAL),
        )
    )
    protected.update(row for row in dispatch_rows.scalars().all() if row is not None)
    return protected


async def _chat_message_batch(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    cutoff: datetime,
    protected: set[uuid.UUID],
    batch_size: int,
) -> list[uuid.UUID]:
    """Old non-voice messages in non-voice conversations, one batch at a time."""
    conversation_ids = select(Conversation.id).where(
        Conversation.tenant_id == tenant_id,
        Conversation.channel != "voice",
    )
    if protected:
        conversation_ids = conversation_ids.where(Conversation.id.not_in(protected))
    stmt = (
        select(Message.id)
        .where(
            Message.conversation_id.in_(conversation_ids),
            Message.timestamp < cutoff,
            Message.channel != "voice",
            Message.is_transcribed.is_(False),
        )
        .limit(batch_size)
    )
    return list((await session.execute(stmt)).scalars().all())


async def _delete_chat_messages(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    cutoff: datetime,
    protected: set[uuid.UUID],
    batch_size: int,
) -> int:
    deleted = 0
    while True:
        ids = await _chat_message_batch(
            session,
            tenant_id=tenant_id,
            cutoff=cutoff,
            protected=protected,
            batch_size=batch_size,
        )
        if not ids:
            return deleted
        # Tool-call records are audit material: keep them, drop the link to the
        # purged message so the FK does not block deletion.
        await session.execute(
            update(Interaction).where(Interaction.message_id.in_(ids)).values(message_id=None)
        )
        deleted += await _delete_ids(session, Message, ids)
        await session.commit()


async def _eligible_chat_conversations(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    cutoff: datetime,
    protected: set[uuid.UUID],
    batch_size: int,
) -> list[uuid.UUID]:
    """Non-voice conversations with no content newer than the cutoff.

    A conversation with a recent message is kept whole; only conversations
    whose entire content has expired are removed.
    """
    recent_message = exists(
        select(Message.id).where(
            Message.conversation_id == Conversation.id,
            Message.timestamp >= cutoff,
        )
    )
    voice_session = exists(
        select(VoiceSession.id).where(VoiceSession.conversation_id == Conversation.id)
    )
    voice_ticket = exists(
        select(VoiceConnectionTicket.id).where(
            VoiceConnectionTicket.conversation_id == Conversation.id
        )
    )
    stmt = (
        select(Conversation.id)
        .where(
            Conversation.tenant_id == tenant_id,
            Conversation.channel != "voice",
            func.coalesce(Conversation.ended_at, Conversation.updated_at, Conversation.created_at)
            < cutoff,
            ~recent_message,
            ~voice_session,
            ~voice_ticket,
        )
        .limit(batch_size)
    )
    if protected:
        stmt = stmt.where(Conversation.id.not_in(protected))
    return list((await session.execute(stmt)).scalars().all())


async def _delete_chat_conversations(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    conversation_ids: list[uuid.UUID],
    batch_size: int,
) -> tuple[int, int]:
    """Delete conversations, their messages and their agent checkpoints.

    Rows that outlive a conversation for audit or business reasons keep their
    row and lose only the conversation link (``conversation_id`` set NULL), so
    audit history, approvals, support cases and tool records survive. Returns
    ``(conversations_deleted, checkpoints_deleted)``.
    """
    if not conversation_ids:
        return 0, 0
    await session.execute(
        update(AuditEvent)
        .where(AuditEvent.conversation_id.in_(conversation_ids))
        .values(conversation_id=None)
    )
    await session.execute(
        update(Interaction)
        .where(Interaction.conversation_id.in_(conversation_ids))
        .values(conversation_id=None, message_id=None)
    )
    await session.execute(
        update(Approval)
        .where(Approval.conversation_id.in_(conversation_ids))
        .values(conversation_id=None)
    )
    await session.execute(
        update(SupportCase)
        .where(SupportCase.conversation_id.in_(conversation_ids))
        .values(conversation_id=None)
    )
    # Null any remaining tool-call links to this conversation's messages before
    # the messages go away (the age-based pass may not have seen every row).
    await session.execute(
        update(Interaction)
        .where(
            Interaction.message_id.in_(
                select(Message.id).where(Message.conversation_id.in_(conversation_ids))
            )
        )
        .values(message_id=None)
    )
    await session.execute(delete(Message).where(Message.conversation_id.in_(conversation_ids)))
    checkpoints = 0
    if await _has_checkpoint_tables(session):
        for conversation_id in conversation_ids:
            prefix = f"agent-{tenant_id}-{conversation_id}-t%"
            for table in CHECKPOINT_TABLES:
                result = await session.execute(
                    text(f"DELETE FROM {table} WHERE thread_id LIKE :prefix"),
                    {"prefix": prefix},
                )
                checkpoints += int(result.rowcount or 0)
    deleted = 0
    for start in range(0, len(conversation_ids), batch_size):
        chunk = conversation_ids[start : start + batch_size]
        deleted += await _delete_ids(session, Conversation, chunk)
    return deleted, checkpoints


async def _purge_chat_tenant(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    cutoff: datetime,
    batch_size: int,
) -> _ChatCounts:
    """Purge non-voice chat content under one tenant's RLS context."""
    counts = _ChatCounts()
    await set_tenant_context(session, str(tenant_id))
    protected = await _protected_conversation_ids(session, tenant_id)
    counts.messages_deleted = await _delete_chat_messages(
        session,
        tenant_id=tenant_id,
        cutoff=cutoff,
        protected=protected,
        batch_size=batch_size,
    )
    while True:
        conversation_ids = await _eligible_chat_conversations(
            session,
            tenant_id=tenant_id,
            cutoff=cutoff,
            protected=protected,
            batch_size=batch_size,
        )
        if not conversation_ids:
            break
        deleted, checkpoints = await _delete_chat_conversations(
            session,
            tenant_id=tenant_id,
            conversation_ids=conversation_ids,
            batch_size=batch_size,
        )
        counts.conversations_deleted += deleted
        counts.checkpoints_deleted += checkpoints
        await session.commit()
        if deleted == 0:
            break
    return counts


async def _purge_outbox_tenant(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    cutoff: datetime,
    batch_size: int,
) -> int:
    """Purge COMPLETED/FAILED/CANCELLED resume_dispatches older than cutoff.

    Deletes in batches to avoid long transactions. Returns the number of rows deleted.
    """
    deleted = 0
    while True:
        # The tenant context is transaction-local (set_config(..., true)) and is
        # cleared by every batch commit below, so it must be re-established on
        # each iteration. Without it the RLS verifier returns NULL, the runtime
        # role sees no rows, and the purge silently deletes nothing.
        await set_tenant_context(session, str(tenant_id))
        ids = (
            (
                await session.execute(
                    select(ResumeDispatch.id)
                    .where(
                        # Explicit tenant predicate in addition to RLS: every other
                        # purge path scopes by tenant in the query itself, and RLS
                        # is bypassed on superuser/admin connections. Without this
                        # a privileged session could purge every tenant's outbox.
                        ResumeDispatch.tenant_id == tenant_id,
                        ResumeDispatch.status.in_(DispatchStatus.TERMINAL),
                        ResumeDispatch.completed_at < cutoff,
                    )
                    .limit(batch_size)
                )
            )
            .scalars()
            .all()
        )
        if not ids:
            return deleted
        deleted += await _delete_ids(session, ResumeDispatch, list(ids))
        await session.commit()


async def _tenant_scoped(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Re-establish and VERIFY the tenant context before every statement.

    R9-C/G20: tenant-local settings are cleared by each commit. A scrub run on
    a privileged connection must never fan out across tenants, so every batch
    statement is preceded by this check, not only the first one.
    """
    await set_tenant_context(session, str(tenant_id))
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        current = (await session.execute(text("SELECT app.current_tenant_id()"))).scalar()
        if str(current) != str(tenant_id):
            raise RuntimeError(
                f"tenant context drift: expected {tenant_id}, database reports {current}"
            )


async def _scrub_content_tenant(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    approval_cutoff: datetime,
    interaction_cutoff: datetime,
    batch_size: int,
) -> _ScrubCounts:
    """Blank content columns of expired, settled rows; keep the rows themselves."""
    counts = _ScrubCounts()
    scrubbed_at = datetime.now(UTC)
    await _tenant_scoped(session, tenant_id)
    protected = await _protected_conversation_ids(session, tenant_id)
    protected_ids = list(protected)
    pending_rows = await session.execute(
        select(Approval.id).where(
            Approval.tenant_id == tenant_id,
            Approval.status == ApprovalStatus.PENDING,
        )
    )
    pending_ids = list(pending_rows.scalars().all())

    while True:
        await _tenant_scoped(session, tenant_id)
        stmt = (
            select(Approval.id)
            .where(
                Approval.tenant_id == tenant_id,
                Approval.status.in_(APPROVAL_SCRUB_STATUSES),
                Approval.scrubbed_at.is_(None),
                func.coalesce(Approval.requested_at, Approval.approved_at, Approval.executed_at)
                < approval_cutoff,
            )
            .limit(batch_size)
        )
        if protected_ids:
            stmt = stmt.where(
                or_(
                    Approval.conversation_id.is_(None),
                    Approval.conversation_id.not_in(protected_ids),
                )
            )
        ids = list((await session.execute(stmt)).scalars().all())
        if not ids:
            break
        await _tenant_scoped(session, tenant_id)
        await session.execute(
            update(Approval)
            .where(Approval.id.in_(ids))
            .values(
                action_description=REDACTION_MARKER,
                action_details=None,
                tool_parameters=None,
                before_state=None,
                after_state=None,
                approver_notes=REDACTION_MARKER,
                scrubbed_at=scrubbed_at,
            )
        )
        counts.approvals_scrubbed += len(ids)
        await session.commit()

    while True:
        await _tenant_scoped(session, tenant_id)
        stmt = (
            select(Interaction.id)
            .where(
                Interaction.tenant_id == tenant_id,
                Interaction.scrubbed_at.is_(None),
                Interaction.status.notin_(
                    (InteractionStatus.PENDING, InteractionStatus.IN_PROGRESS)
                ),
                func.coalesce(Interaction.completed_at, Interaction.started_at)
                < interaction_cutoff,
            )
            .limit(batch_size)
        )
        if pending_ids:
            stmt = stmt.where(
                or_(Interaction.approval_id.is_(None), Interaction.approval_id.not_in(pending_ids))
            )
        if protected_ids:
            stmt = stmt.where(
                or_(
                    Interaction.conversation_id.is_(None),
                    Interaction.conversation_id.not_in(protected_ids),
                )
            )
        ids = list((await session.execute(stmt)).scalars().all())
        if not ids:
            break
        await _tenant_scoped(session, tenant_id)
        await session.execute(
            update(Interaction)
            .where(Interaction.id.in_(ids))
            .values(
                tool_parameters=None,
                result=None,
                error_message=REDACTION_MARKER,
                scrubbed_at=scrubbed_at,
            )
        )
        counts.interactions_scrubbed += len(ids)
        await session.commit()
    return counts


def _safe_audit_value(value: Any) -> Any:
    """Keep only identifiers, counts, statuses and window values."""
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:/@-]{0,80}", value):
        return value
    return REDACTION_MARKER


def _scrub_audit_details(details: Any) -> tuple[Any, list[str]]:
    """Return redacted details plus the names of the keys that were replaced."""
    if not isinstance(details, dict):
        return REDACTION_MARKER, ["<root>"]
    result: dict[str, Any] = {}
    redacted: list[str] = []
    for key, value in details.items():
        if key in AUDIT_SCRUB_ALLOWED_KEYS:
            result[key] = _safe_audit_value(value)
        else:
            result[key] = REDACTION_MARKER
            redacted.append(str(key))
    return result, redacted


async def scrub_audit_details(
    *,
    session_factory: Callable[..., AsyncSession] = AsyncSessionLocal,
    dry_run: bool = True,
    emit: Callable[[str], None] = logger.info,
) -> dict[str, Any]:
    """Pre-G18 remediation for historical ``audit_events.details``.

    DRY RUN BY DEFAULT and even the real mode requires
    ``AUDIT_DETAILS_SCRUB_ENABLED=true``. This repository never runs the real
    mode against a real database; the operator must take a verified backup
    first. See docs/AUDIT_DETAILS_SCRUB.md.
    """
    if not dry_run:
        if not settings.AUDIT_DETAILS_SCRUB_ENABLED:
            raise ValueError("AUDIT_DETAILS_SCRUB_ENABLED=false; refusing real audit-details scrub")
        if settings.LEGAL_HOLD:
            raise ValueError("LEGAL_HOLD=true; refusing real audit-details scrub")
    scanned = 0
    changed = 0
    redacted_keys: dict[str, int] = {}
    async with session_factory() as session:
        tenant_ids = await _tenant_ids(session)
        for tenant_id in tenant_ids:
            await _tenant_scoped(session, tenant_id)
            rows = await session.execute(
                select(AuditEvent.id, AuditEvent.details).where(AuditEvent.tenant_id == tenant_id)
            )
            for event_id, details in rows.all():
                scanned += 1
                new_details, redacted = _scrub_audit_details(details)
                if redacted or new_details != details:
                    changed += 1
                    for key in redacted:
                        redacted_keys[key] = redacted_keys.get(key, 0) + 1
                    if not dry_run:
                        await _tenant_scoped(session, tenant_id)
                        await session.execute(
                            update(AuditEvent)
                            .where(AuditEvent.id == event_id)
                            .values(details=new_details)
                        )
                        await session.commit()
    result = {
        "mode": "dry-run" if dry_run else "apply",
        "rows_scanned": scanned,
        "rows_needing_change": changed,
        "rows_changed": 0 if dry_run else changed,
        "redacted_keys": dict(sorted(redacted_keys.items())),
    }
    emit(f"[audit-details-scrub] {json.dumps(result, sort_keys=True)}")
    return result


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

        # Artifacts reference the session: null their session_id first so
        # the session delete cannot trip the composite FK's SET NULL action
        # (which would also null the NOT NULL tenant_id on dialects without
        # column-scoped SET NULL). Artifact rows themselves are deleted
        # below after unlink, or restored to READY on unlink failure.
        if session_ids:
            await session.execute(
                update(VoiceAudioArtifact)
                .where(VoiceAudioArtifact.session_id.in_(sorted(session_ids)))
                .values(session_id=None)
            )
        # Tickets reference the session (NO ACTION): delete them first or the
        # session delete below fails its FK. Tickets are short-lived rows;
        # purging them with their (already terminal) session is intended.
        if session_ids:
            await session.execute(
                delete(VoiceConnectionTicket).where(
                    VoiceConnectionTicket.voice_session_id.in_(sorted(session_ids))
                )
            )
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
    status: str = RetentionRunStatus.RUNNING,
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
            status=status,
            worker_id=worker_id,
            started_at=now,
        )
        session.add(row)
    else:
        row.cutoff = cutoff
        row.retention_days = days
        row.status = status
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
    chat_days: int,
    outbox_days: int,
    approval_days: int,
    interaction_days: int,
    audio_root: str | None,
    worker_id: str,
    emit: Callable[[str], None],
    batch_size: int,
) -> RetentionReport:
    window_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    # R9-C: all cutoffs are frozen once for the whole run, including the two
    # content-scrub windows, so row age cannot change mid-run.
    cutoff = now - timedelta(days=days)
    chat_cutoff = now - timedelta(days=chat_days)
    outbox_cutoff = now - timedelta(days=outbox_days)
    approval_cutoff = now - timedelta(days=approval_days)
    interaction_cutoff = now - timedelta(days=interaction_days)
    totals = _Counts()
    chat_totals = _ChatCounts()
    scrub_totals = _ScrubCounts()
    outbox_totals = 0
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
            # G16: chat purge runs under the same advisory lock and tenant
            # context. A failure is counted and audited, never fatal to the
            # rest of the tenants.
            try:
                chat = await _purge_chat_tenant(
                    session,
                    tenant_id=tenant_id,
                    cutoff=chat_cutoff,
                    batch_size=batch_size,
                )
            except Exception:  # noqa: BLE001 - counted, audited, never fatal
                logger.exception("chat retention failed for tenant %s", tenant_id)
                await session.rollback()
                chat = _ChatCounts(failures=1)
            counts.messages_deleted += chat.messages_deleted
            counts.checkpoints_deleted += chat.checkpoints_deleted
            counts.failures += chat.failures
            chat_totals.messages_deleted += chat.messages_deleted
            chat_totals.conversations_deleted += chat.conversations_deleted
            chat_totals.checkpoints_deleted += chat.checkpoints_deleted
            chat_totals.failures += chat.failures
            # R3/G17: outbox purge for terminal resume_dispatches
            try:
                outbox_deleted = await _purge_outbox_tenant(
                    session,
                    tenant_id=tenant_id,
                    cutoff=outbox_cutoff,
                    batch_size=batch_size,
                )
            except Exception:  # noqa: BLE001 - counted, audited, never fatal
                logger.exception("outbox retention failed for tenant %s", tenant_id)
                await session.rollback()
                outbox_deleted = 0
                counts.failures += 1
            counts.outbox_dispatches_deleted += outbox_deleted
            outbox_totals += outbox_deleted
            # R9-C/G22: scrub content columns of settled, expired rows. Rows and
            # their binding/audit references are kept; a second run is a no-op.
            try:
                scrub = await _scrub_content_tenant(
                    session,
                    tenant_id=tenant_id,
                    approval_cutoff=approval_cutoff,
                    interaction_cutoff=interaction_cutoff,
                    batch_size=batch_size,
                )
            except Exception:  # noqa: BLE001 - counted, audited, never fatal
                logger.exception("content scrub failed for tenant %s", tenant_id)
                await session.rollback()
                scrub = _ScrubCounts(failures=1)
            scrub_totals.approvals_scrubbed += scrub.approvals_scrubbed
            scrub_totals.interactions_scrubbed += scrub.interactions_scrubbed
            scrub_totals.failures += scrub.failures
            counts.failures += scrub.failures
            for name in COUNTERS:
                setattr(totals, name, getattr(totals, name) + getattr(counts, name))
            await set_tenant_context(session, str(tenant_id))
            # Tenant audit only when the chat purge did something or failed.
            if chat.messages_deleted or chat.conversations_deleted or chat.failures:
                await record_event(
                    session,
                    tenant_id=tenant_id,
                    actor_id=None,
                    action="retention.chat_purge",
                    resource_type="conversation",
                    description="Chat retention purge completed",
                    details={
                        "window_days": chat_days,
                        "cutoff": chat_cutoff.isoformat(),
                        "messages_deleted": chat.messages_deleted,
                        "conversations_deleted": chat.conversations_deleted,
                        "checkpoints_deleted": chat.checkpoints_deleted,
                        "failures": chat.failures,
                    },
                    category="system",
                    actor_type="system",
                )
            # Tenant audit for outbox purge.
            if outbox_deleted or counts.failures:
                await record_event(
                    session,
                    tenant_id=tenant_id,
                    actor_id=None,
                    action="retention.outbox_purge",
                    resource_type="resume_dispatch",
                    description="Outbox retention purge completed",
                    details={
                        "window_days": outbox_days,
                        "cutoff": outbox_cutoff.isoformat(),
                        "dispatches_deleted": outbox_deleted,
                        "failures": counts.failures,
                    },
                    category="system",
                    actor_type="system",
                )
            # R9-C: tenant audit only when the scrub did something or failed.
            if scrub.approvals_scrubbed or scrub.interactions_scrubbed or scrub.failures:
                await record_event(
                    session,
                    tenant_id=tenant_id,
                    actor_id=None,
                    action="retention.content_scrub",
                    resource_type="approval",
                    description="Content-column scrub completed",
                    details={
                        "approval_window_days": approval_days,
                        "interaction_window_days": interaction_days,
                        "approvals_scrubbed": scrub.approvals_scrubbed,
                        "interactions_scrubbed": scrub.interactions_scrubbed,
                        "failures": scrub.failures,
                    },
                    category="system",
                    actor_type="system",
                )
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
        emit(
            "[retention] chat purge: "
            f"messages={chat_totals.messages_deleted} "
            f"conversations={chat_totals.conversations_deleted} "
            f"checkpoints={chat_totals.checkpoints_deleted} "
            f"failures={chat_totals.failures}"
        )
        emit(f"[retention] outbox purge: dispatches_deleted={outbox_totals}")
        emit(
            "[retention] content scrub: "
            f"approvals={scrub_totals.approvals_scrubbed} "
            f"interactions={scrub_totals.interactions_scrubbed} "
            f"failures={scrub_totals.failures}"
        )

    return RetentionReport(
        status=run.status,
        retention_days=days,
        run_id=run.id,
        tenants=len(tenant_ids),
        cutoff=cutoff,
        chat_messages_deleted=chat_totals.messages_deleted,
        conversations_deleted=chat_totals.conversations_deleted,
        approvals_scrubbed=scrub_totals.approvals_scrubbed,
        interactions_scrubbed=scrub_totals.interactions_scrubbed,
        **totals.as_dict(),
    )


async def run_retention(
    *,
    session_factory: Callable[..., AsyncSession] = AsyncSessionLocal,
    now: datetime | None = None,
    batch_size: int = BATCH_SIZE,
    retention_days: int | None = None,
    chat_retention_days: int | None = None,
    outbox_retention_days: int | None = None,
    approval_retention_days: int | None = None,
    interaction_retention_days: int | None = None,
    audio_root: str | None = None,
    worker_id: str | None = None,
    emit: Callable[[str], None] = logger.info,
    acquire_lock: bool = True,
) -> RetentionReport:
    """Purge expired voice, chat, and outbox data; return a report even when skipped."""
    days = settings.VOICE_TRANSCRIPT_RETENTION_DAYS if retention_days is None else retention_days
    chat_days = settings.CHAT_RETENTION_DAYS if chat_retention_days is None else chat_retention_days
    outbox_days = (
        settings.OUTBOX_RETENTION_DAYS if outbox_retention_days is None else outbox_retention_days
    )
    approval_days = (
        settings.APPROVAL_CONTENT_RETENTION_DAYS
        if approval_retention_days is None
        else approval_retention_days
    )
    interaction_days = (
        settings.INTERACTION_CONTENT_RETENTION_DAYS
        if interaction_retention_days is None
        else interaction_retention_days
    )
    if settings.LEGAL_HOLD:
        emit("[retention] LEGAL_HOLD=true: refusing every delete and content scrub")
        held_now = now or datetime.now(UTC)
        held_worker = worker_id or f"helix-{uuid.uuid4().hex[:8]}"
        async with session_factory() as session:
            held_run = await _upsert_run(
                session,
                window_start=held_now.replace(hour=0, minute=0, second=0, microsecond=0),
                cutoff=held_now,
                days=days,
                worker_id=held_worker,
                status=RetentionRunStatus.HELD,
            )
            held_run.finished_at = held_now
            await session.commit()
        return RetentionReport(
            status=RetentionRunStatus.HELD,
            retention_days=days,
            run_id=held_run.id,
        )
    if chat_days < 1:
        raise ValueError(f"chat retention days must be >=1, got {chat_days}")
    if outbox_days < 1:
        raise ValueError(f"outbox retention days must be >=1, got {outbox_days}")
    if approval_days < 1 or interaction_days < 1:
        raise ValueError("content retention days must be >=1")
    if days == 0:
        waiver = settings.RETENTION_WAIVER_REASON.strip()
        if not waiver:
            raise ValueError(
                "retention days must be >=1, or 0 with a non-empty "
                "RETENTION_WAIVER_REASON (reason is logged at startup)"
            )
        emit(f"[retention] VOICE_TRANSCRIPT_RETENTION_DAYS=0 with waiver: {waiver}")
        emit("[retention] automatic purge disabled (voice and chat)")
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
            chat_days=chat_days,
            outbox_days=outbox_days,
            approval_days=approval_days,
            interaction_days=interaction_days,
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
    # R9-C: audit-details remediation is a separate, dry-run-first command.
    dry_run, apply = _audit_details_mode()
    if dry_run or apply:
        # Dry run always wins when both are supplied.
        result = await scrub_audit_details(dry_run=not (apply and not dry_run), emit=print)
        print(json.dumps(result, sort_keys=True), flush=True)
        return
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


def _audit_details_mode() -> tuple[bool, bool]:
    """Return (dry_run, apply) for the pre-G18 details scrub flags."""
    import sys

    argv = sys.argv[1:]
    dry = any(a in {"--dry-run", "--audit-details-dry-run"} for a in argv)
    apply = "--scrub-audit-details" in argv
    return dry, apply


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

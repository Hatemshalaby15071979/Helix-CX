"""Voice session lifecycle management (P5.2).

All identity comes from the authenticated Principal. Conversation ownership is
verified before any audio is accepted.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import Principal
from app.db.tenant_context import commit_and_refresh
from app.models import Conversation, VoiceSession
from app.models.audit_event import AuditEventType
from app.models.voice_session import VoiceSessionStatus, can_transition
from app.services.audit import record_event


async def create_session(
    session: AsyncSession,
    principal: Principal,
    *,
    conversation_id: uuid.UUID,
    language: str = "ar",
) -> VoiceSession:
    """Create a tenant-bound voice session after verifying conversation ownership."""
    owned = (
        await session.execute(
            select(Conversation.id).where(
                Conversation.id == conversation_id,
                Conversation.tenant_id == principal.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if owned is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

    row = VoiceSession(
        tenant_id=principal.tenant_id,
        conversation_id=conversation_id,
        actor_id=principal.user_id,
        status=VoiceSessionStatus.CREATED,
        language=language if language in {"ar", "en"} else "ar",
        stt_provider=settings.VOICE_STT_PROVIDER or "disabled",
        tts_provider=settings.VOICE_TTS_PROVIDER or "disabled",
        data_region=settings.VOICE_DATA_REGION,
        retention_policy=settings.VOICE_PROVIDER_RETENTION_POLICY,
        turn_id=uuid.uuid4(),
        generation_id=uuid.uuid4(),
    )
    session.add(row)
    await session.flush()
    await record_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        action="voice.session_created",
        resource_type="voice_session",
        resource_id=str(row.id),
        description="voice session created",
        details={"conversation_id": str(conversation_id), "language": row.language},
        category=AuditEventType.USER_ACTION,
    )
    await commit_and_refresh(session, row, row.tenant_id)
    return row


async def get_owned_session(
    session: AsyncSession, session_id: uuid.UUID, tenant_id: uuid.UUID
) -> VoiceSession:
    row = (
        await session.execute(
            select(VoiceSession).where(
                VoiceSession.id == session_id, VoiceSession.tenant_id == tenant_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice session not found")
    return row


async def transition(
    session: AsyncSession,
    row: VoiceSession,
    target: str,
    *,
    reason: str = "",
    error_code: str | None = None,
) -> VoiceSession:
    """Apply a legal lifecycle transition only. Illegal transitions fail closed."""
    if not can_transition(row.status, target):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"invalid voice session transition: {row.status} -> {target}",
        )
    row.status = target
    row.last_activity_at = datetime.now(UTC)
    if error_code:
        row.error_code = error_code[:80]
    if target in VoiceSessionStatus.TERMINAL:
        row.completed_at = row.last_activity_at
        row.ended_reason = reason[:80]
    await commit_and_refresh(session, row, row.tenant_id)
    return row


async def begin_turn(session: AsyncSession, row: VoiceSession) -> VoiceSession:
    """Start a new conversation turn with fresh turn/generation identifiers."""
    row.current_turn += 1
    row.turn_id = uuid.uuid4()
    row.generation_id = uuid.uuid4()
    row.transcription_status = "listening"
    row.response_status = "idle"
    row.cancellation_requested = False
    row.last_activity_at = datetime.now(UTC)
    await commit_and_refresh(session, row, row.tenant_id)
    return row


async def request_cancellation(session: AsyncSession, row: VoiceSession) -> VoiceSession:
    """Mark cancellation; the transport invalidates stale generation ids."""
    row.cancellation_requested = True
    row.last_activity_at = datetime.now(UTC)
    await commit_and_refresh(session, row, row.tenant_id)
    return row


__all__ = [
    "create_session",
    "get_owned_session",
    "transition",
    "begin_turn",
    "request_cancellation",
]

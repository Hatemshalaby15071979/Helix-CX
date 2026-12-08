"""Durable voice session state (P5.2)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class VoiceSessionStatus:
    CREATED = "created"
    CONNECTED = "connected"
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    PROCESSING = "processing"
    RESPONDING = "responding"
    INTERRUPTED = "interrupted"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    TERMINAL = frozenset({COMPLETED, FAILED, CANCELLED})


VALID_TRANSITIONS: dict[str, frozenset[str]] = {
    VoiceSessionStatus.CREATED: frozenset(
        {VoiceSessionStatus.CONNECTED, VoiceSessionStatus.CANCELLED, VoiceSessionStatus.FAILED}
    ),
    VoiceSessionStatus.CONNECTED: frozenset(
        {
            VoiceSessionStatus.LISTENING,
            VoiceSessionStatus.PAUSED,
            VoiceSessionStatus.CANCELLED,
            VoiceSessionStatus.FAILED,
        }
    ),
    VoiceSessionStatus.LISTENING: frozenset(
        {
            VoiceSessionStatus.TRANSCRIBING,
            VoiceSessionStatus.INTERRUPTED,
            VoiceSessionStatus.PAUSED,
            VoiceSessionStatus.CANCELLED,
            VoiceSessionStatus.FAILED,
        }
    ),
    VoiceSessionStatus.TRANSCRIBING: frozenset(
        {
            VoiceSessionStatus.PROCESSING,
            VoiceSessionStatus.INTERRUPTED,
            VoiceSessionStatus.CANCELLED,
            VoiceSessionStatus.FAILED,
        }
    ),
    VoiceSessionStatus.PROCESSING: frozenset(
        {
            VoiceSessionStatus.RESPONDING,
            VoiceSessionStatus.INTERRUPTED,
            VoiceSessionStatus.CANCELLED,
            VoiceSessionStatus.FAILED,
        }
    ),
    VoiceSessionStatus.RESPONDING: frozenset(
        {
            VoiceSessionStatus.LISTENING,
            VoiceSessionStatus.INTERRUPTED,
            VoiceSessionStatus.COMPLETED,
            VoiceSessionStatus.CANCELLED,
            VoiceSessionStatus.FAILED,
        }
    ),
    VoiceSessionStatus.INTERRUPTED: frozenset(
        {
            VoiceSessionStatus.LISTENING,
            VoiceSessionStatus.CANCELLED,
            VoiceSessionStatus.COMPLETED,
            VoiceSessionStatus.FAILED,
        }
    ),
    VoiceSessionStatus.PAUSED: frozenset(
        {VoiceSessionStatus.LISTENING, VoiceSessionStatus.CANCELLED, VoiceSessionStatus.COMPLETED}
    ),
}


def can_transition(current: str, target: str) -> bool:
    if current in VoiceSessionStatus.TERMINAL:
        return False
    return target in VALID_TRANSITIONS.get(current, frozenset())


class VoiceSession(Base):
    __tablename__ = "voice_sessions"

    __table_args__ = (
        Index("ix_voice_sessions_tenant_status", "tenant_id", "status"),
        Index("ix_voice_sessions_conversation", "tenant_id", "conversation_id"),
        UniqueConstraint("tenant_id", "id", name="uq_voice_sessions_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_voice_sessions_tenant_conversation_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "actor_id"],
            ["users.tenant_id", "users.id"],
            name="fk_voice_sessions_tenant_actor_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    status: Mapped[str] = mapped_column(
        String(20), default=VoiceSessionStatus.CREATED, nullable=False
    )
    language: Mapped[str] = mapped_column(String(10), default="ar", nullable=False)
    stt_provider: Mapped[str] = mapped_column(String(40), default="disabled", nullable=False)
    tts_provider: Mapped[str] = mapped_column(String(40), default="disabled", nullable=False)
    data_region: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    retention_policy: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    current_turn: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    turn_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, default=uuid.uuid4
    )
    generation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, default=uuid.uuid4
    )
    transcription_status: Mapped[str] = mapped_column(String(20), default="idle", nullable=False)
    response_status: Mapped[str] = mapped_column(String(20), default="idle", nullable=False)
    cancellation_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)


__all__ = ["VoiceSession", "VoiceSessionStatus", "VALID_TRANSITIONS", "can_transition"]

"""Audio artifact registration for stored voice sessions (G7).

The audio bytes themselves live under ``VOICE_AUDIO_STORAGE_DIR``; this table
is the tenant-owned index the retention worker uses to find and remove them.
A file is written before its row becomes READY, and the row is marked DELETING
before the file is unlinked, so no live row ever points at a removed file and
a failed unlink can be retried on the next run.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, ForeignKeyConstraint, Index, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class AudioArtifactState:
    PENDING = "pending"
    READY = "ready"
    DELETING = "deleting"
    FAILED = "failed"


class VoiceAudioArtifact(Base):
    __tablename__ = "voice_audio_artifacts"

    __table_args__ = (
        Index("ix_voice_audio_artifact_tenant_session", "tenant_id", "session_id", unique=True),
        Index("ix_voice_audio_artifact_tenant_created", "tenant_id", "created_at"),
        # NOTE: the PostgreSQL migration uses the column-scoped form
        # ON DELETE SET NULL (session_id) so tenant_id (NOT NULL) survives a
        # session delete. SQLAlchemy/SQLite cannot compile that phrase, so
        # the model states plain SET NULL; the migration is authoritative.
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["voice_sessions.tenant_id", "voice_sessions.id"],
            name="fk_voice_audio_artifacts_tenant_session_id",
            ondelete="SET NULL",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    state: Mapped[str] = mapped_column(
        String(20), default=AudioArtifactState.PENDING, nullable=False
    )
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )


__all__ = ["AudioArtifactState", "VoiceAudioArtifact"]

"""Conversation model for tracking customer interactions."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class ConversationChannel(StrEnum):
    """Conversation channels."""

    VOICE = "voice"
    CHAT = "chat"
    EMAIL = "email"
    SOCIAL = "social"
    SELF_SERVICE = "self_service"


class ConversationLanguage(StrEnum):
    """Conversation languages."""

    ARABIC = "ar"
    ENGLISH = "en"


class ConversationStatus(StrEnum):
    """Conversation status."""

    ACTIVE = "active"
    ENDED = "ended"
    TRANSFERRED = "transferred"
    ESCALATED = "escalated"


class Conversation(Base):
    """Conversation model representing a customer interaction session."""

    __tablename__ = "conversations"

    __table_args__ = (
        Index("ix_conversations_tenant_status", "tenant_id", "status"),
        # Referenced by the approvals composite tenant-aware FK.
        UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_conversations_tenant_customer_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "agent_id"],
            ["users.tenant_id", "users.id"],
            name="fk_conversations_tenant_agent_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "transferred_to"],
            ["users.tenant_id", "users.id"],
            name="fk_conversations_tenant_transferred_to",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # Channel and language
    # voice, chat, email, social, self_service
    channel: Mapped[str] = mapped_column(String(50), nullable=False)
    # 'ar', 'en'
    language: Mapped[str] = mapped_column(String(10), default=ConversationLanguage.ARABIC)

    # Timing
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Sentiment and context
    sentiment_score: Mapped[float | None] = mapped_column(nullable=True)  # -1 to 1
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    # Status and escalation
    status: Mapped[str] = mapped_column(String(20), default=ConversationStatus.ACTIVE)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    transferred_to: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # Metadata
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    # critical, high, normal, low
    priority: Mapped[str] = mapped_column(String(20), default="normal")

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    # Relationships
    tenant = relationship("Tenant", back_populates="conversations")
    customer = relationship("Customer", back_populates="conversations")
    agent = relationship("User", foreign_keys=[agent_id], back_populates="conversations")
    messages = relationship("Message", back_populates="conversation", cascade="all, delete-orphan")
    interactions = relationship(
        "Interaction", back_populates="conversation", cascade="all, delete-orphan"
    )
    audit_events = relationship(
        "AuditEvent", back_populates="conversation", cascade="all, delete-orphan"
    )

    def get_duration(self) -> int | None:
        """Get conversation duration in seconds."""
        if self.ended_at:
            return int((self.ended_at - self.started_at).total_seconds())
        if self.duration_seconds:
            return self.duration_seconds
        return None

    def is_active(self) -> bool:
        """Check if conversation is still active."""
        return self.status == ConversationStatus.ACTIVE

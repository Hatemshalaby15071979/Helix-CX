"""Audit event model for tracking system actions."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class AuditEventType(StrEnum):
    """Audit event types."""

    AUTH = "auth"
    DATA = "data"
    SYSTEM = "system"
    SECURITY = "security"
    USER_ACTION = "user_action"
    AGENT_ACTION = "agent_action"
    API = "api"


class AuditEventSeverity(StrEnum):
    """Audit event severity levels."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class AuditEvent(Base):
    """Audit event model for tracking system actions and changes."""

    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )

    # Actor info
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)  # user, system, agent, api

    # Event details
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(50), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Description
    description: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    # Arabic-specific description fields
    description_ar: Mapped[str | None] = mapped_column(Text, nullable=True)

    # IP and location
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    location: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Timestamps
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    # Related entities
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # Metadata
    severity: Mapped[str] = mapped_column(String(20), default=AuditEventSeverity.INFO)
    category: Mapped[str] = mapped_column(String(50))  # auth, data, system, security, etc.

    # Relationships
    tenant = relationship("Tenant", back_populates="audit_events")
    actor = relationship("User", foreign_keys=[actor_id], back_populates="audit_events")
    conversation = relationship("Conversation", back_populates="audit_events")

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "actor_id"],
            ["users.tenant_id", "users.id"],
            name="fk_audit_events_tenant_actor_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_audit_events_tenant_conversation_id",
        ),
        Index("idx_audit_events_tenant_time", "tenant_id", "occurred_at"),
        Index("idx_audit_events_action", "action"),
        Index("idx_audit_events_actor", "actor_id"),
    )

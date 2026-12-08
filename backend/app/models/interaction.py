"""Interaction model for agent-tool interactions and approvals."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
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


class InteractionStatus(str):
    """Interaction status values."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"
    COMPLETED = "completed"


class InteractionPriority(str):
    """Interaction priority levels."""

    CRITICAL = "critical"
    HIGH = "high"
    NORMAL = "normal"
    LOW = "low"


class Interaction(Base):
    """Interaction model for tracking agent-tool executions and approvals."""

    __tablename__ = "interactions"

    __table_args__ = (
        Index("ix_interactions_tenant_status", "tenant_id", "status"),
        UniqueConstraint("tenant_id", "id", name="uq_interactions_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "agent_id"],
            ["users.tenant_id", "users.id"],
            name="fk_interactions_tenant_agent_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "approval_id"],
            ["approvals.tenant_id", "approvals.id"],
            name="fk_interactions_tenant_approval_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_interactions_tenant_conversation_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )

    # Agent info
    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    # Tool/Action details
    tool_name: Mapped[str] = mapped_column(String(100), nullable=False)
    tool_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    tool_parameters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    # Execution status
    status: Mapped[str] = mapped_column(String(20), default=InteractionStatus.PENDING)

    # Approval requirements
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    approval_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approval_granted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Execution details
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Results
    result: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Arabic-specific fields
    tool_description_ar: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Escalation
    is_escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)

    # Retry tracking
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=3)

    # Conversation context
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("messages.id"), nullable=True
    )

    # Metadata
    priority: Mapped[str] = mapped_column(String(20), default=InteractionPriority.NORMAL)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)

    # G22: set when content columns are scrubbed; the row itself is retained.
    scrubbed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Tool execution info
    tool_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Relationships
    tenant = relationship("Tenant", back_populates="interactions")
    agent = relationship("User", foreign_keys=[agent_id], back_populates="interactions")
    approval = relationship("Approval", back_populates="interactions", foreign_keys=[approval_id])
    conversation = relationship("Conversation", back_populates="interactions")
    message = relationship("Message")

    def to_dict(self) -> dict:
        """Convert model to dictionary for API response."""
        result = {}
        for key, value in self.__dict__.items():
            if not key.startswith("_"):
                if hasattr(value, "isoformat"):
                    result[key] = value.isoformat()
                elif key == "id":
                    result[key] = str(value)
                else:
                    result[key] = value
        return result

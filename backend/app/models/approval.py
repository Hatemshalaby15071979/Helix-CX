"""Approval workflow model for agent tool use authorization."""

import uuid
from datetime import UTC, datetime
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


class ApprovalStatus(str):
    """Approval status values."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ApprovalPriority(str):
    """Approval priority levels."""

    CRITICAL = "critical"
    HIGH = "high"
    NORMAL = "normal"
    LOW = "low"


class Approval(Base):
    """Approval model for agent tool use and action authorization."""

    __tablename__ = "approvals"

    __table_args__ = (
        Index("ix_approvals_tenant_status", "tenant_id", "status"),
        Index("ix_approvals_tenant_fingerprint", "tenant_id", "action_fingerprint"),
        Index("ix_approvals_conversation", "tenant_id", "conversation_id"),
        # Tenant-aware composite FK: an approval cannot point at a conversation
        # belonging to a different tenant, even if someone forges the UUID.
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_approvals_tenant_conversation",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_approvals_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "requester_id"],
            ["users.tenant_id", "users.id"],
            name="fk_approvals_tenant_requester_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "approver_id"],
            ["users.tenant_id", "users.id"],
            name="fk_approvals_tenant_approver_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "assigned_to_id"],
            ["users.tenant_id", "users.id"],
            name="fk_approvals_tenant_assigned_to_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "execution_interaction_id"],
            ["interactions.tenant_id", "interactions.id"],
            name="fk_approvals_tenant_execution_interaction_id",
            use_alter=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )

    # Durable binding to the conversation and graph execution this approval
    # belongs to. NULL is allowed for legacy / non-agent approvals so existing
    # records remain valid; when present, values are immutable and checked on
    # resume and execution.
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    execution_thread: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Requester info
    requester_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    # Action details
    # tool_use, api_call, etc.
    action_type: Mapped[str] = mapped_column(String(100), nullable=False)
    action_description: Mapped[str] = mapped_column(Text, nullable=False)
    action_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    # Binding to the exact action. The fingerprint covers the tool name and the
    # canonicalised parameters, so an approval issued for one operation cannot
    # authorise another. ``tool_parameters`` is the payload that will run; it is
    # never re-read from the caller at execution time.
    tool_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    tool_parameters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    action_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Approval status
    status: Mapped[str] = mapped_column(String(20), default=ApprovalStatus.PENDING)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_in_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Absolute expiry, computed when the request is raised. A relative value is
    # ambiguous once the row has been stored.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Execution. ``executed_at`` is the replay guard: an approval authorises one
    # execution, and the row is locked while it runs.
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    execution_interaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # G22: set when content columns are scrubbed; the row itself is retained.
    scrubbed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Approver info
    approver_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    approver_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Escalation
    is_escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # Priority
    priority: Mapped[str] = mapped_column(String(20), default=ApprovalPriority.NORMAL)

    # Metadata
    review_required: Mapped[bool] = mapped_column(Boolean, default=True)
    can_auto_approve: Mapped[bool] = mapped_column(Boolean, default=False)

    # Relationships
    tenant = relationship("Tenant", back_populates="approvals")
    requester = relationship(
        "User", foreign_keys=[requester_id], back_populates="requested_approvals"
    )
    approver = relationship("User", foreign_keys=[approver_id], back_populates="approved_approvals")
    interactions = relationship(
        "Interaction", back_populates="approval", foreign_keys="Interaction.approval_id"
    )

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

"""User model."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class User(Base):
    """User model."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False, index=True
    )
    # Email is unique per tenant, not globally: two organisations may each have
    # an admin@company.com. The composite constraint is declared in
    # __table_args__ below.
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    token_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # Preferences and settings
    preferences: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_users_tenant_id_id"),
        UniqueConstraint("tenant_id", "email", name="uq_users_tenant_email"),
        Index("ix_users_tenant_active", "tenant_id", "is_active"),
    )

    # Relationships
    tenant = relationship("Tenant", back_populates="users")
    # Read-only convenience view; authorisation reads ``user_roles`` so that
    # is_active / expires_at are enforced (see User.active_role_names).
    roles = relationship(
        "Role",
        secondary="user_roles",
        primaryjoin="User.id == UserRole.user_id",
        secondaryjoin="Role.id == UserRole.role_id",
        back_populates="users",
        viewonly=True,
        lazy="selectin",
        overlaps="user_roles",
    )
    user_roles = relationship(
        "UserRole",
        back_populates="user",
        lazy="selectin",
        foreign_keys="UserRole.user_id",
    )
    conversations = relationship(
        "Conversation",
        primaryjoin="Conversation.agent_id == User.id",
        back_populates="agent",
        lazy="selectin",
    )
    sent_messages = relationship(
        "Message",
        back_populates="sender",
        lazy="selectin",
        foreign_keys="[Message.sender_id]",
        primaryjoin="Message.sender_id == User.id",
    )
    requested_approvals = relationship(
        "Approval", foreign_keys="Approval.requester_id", back_populates="requester"
    )
    approved_approvals = relationship(
        "Approval", foreign_keys="Approval.approver_id", back_populates="approver"
    )
    interactions = relationship(
        "Interaction", foreign_keys="Interaction.agent_id", back_populates="agent"
    )
    audit_events = relationship("AuditEvent", back_populates="actor")
    # Deliberately lazy="raise": an unloaded relationship would otherwise fail
    # with an opaque MissingGreenlet error in async code. Load it explicitly.
    refresh_tokens = relationship("RefreshToken", back_populates="user", lazy="raise")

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

    @property
    def role_names(self) -> list[str]:
        """Names of every role ever assigned to this user (including inactive).

        Kept for display. Use :meth:`active_role_names` for authorisation.
        """
        return [r.name for r in self.roles if r.is_active]

    @property
    def active_role_names(self) -> list[str]:
        """Names of roles that are currently granted and unexpired."""
        return [
            assignment.role.name
            for assignment in self.user_roles
            if assignment.is_current() and assignment.role is not None
        ]

    def has_role(self, role_name: str) -> bool:
        """Check if user currently holds a specific role."""
        return role_name in self.active_role_names

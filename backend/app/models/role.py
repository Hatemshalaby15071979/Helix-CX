"""Role and Permission models for RBAC."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Integer, String, Table, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

# Association table for the role -> permission many-to-many relationship.
# The user -> role link is *not* a bare table: it is the mapped ``UserRole``
# class below, because an assignment carries audit metadata (who granted it,
# when, whether it has expired) that a plain association table cannot hold.
permission_roles_table = Table(
    "permission_roles",
    Base.metadata,
    Column("permission_id", UUID(as_uuid=True), ForeignKey("permissions.id"), primary_key=True),
    Column("role_id", UUID(as_uuid=True), ForeignKey("roles.id"), primary_key=True),
)


class Permission(Base):
    """Permission model."""

    __tablename__ = "permissions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # e.g., "customer", "document"
    resource: Mapped[str] = mapped_column(String(100), nullable=False)
    # e.g., "read", "write", "delete"
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    conditions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    # Relationships
    roles = relationship("Role", secondary=permission_roles_table, back_populates="permissions")


class Role(Base):
    """Role model for RBAC.

    Eight roles: superadmin, admin, manager, supervisor, agent, kbase,
    auditor, viewer.
    """

    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_system_role: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    hierarchy: Mapped[int] = mapped_column(Integer, default=0)  # Higher = more permissions
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    # Relationships
    permissions = relationship(
        "Permission", secondary=permission_roles_table, back_populates="roles"
    )
    # Read-only convenience view of the *active* assignments. Authorisation
    # decisions must go through UserRole so that is_active/expires_at are
    # honoured; this relationship exists for display and serialisation only.
    users = relationship(
        "User",
        secondary="user_roles",
        primaryjoin="Role.id == UserRole.role_id",
        secondaryjoin="User.id == UserRole.user_id",
        back_populates="roles",
        viewonly=True,
        lazy="selectin",
        overlaps="user_roles",
    )
    user_roles = relationship("UserRole", back_populates="role", lazy="selectin")

    # Class-level role definitions
    ROLES = {
        "superadmin": {"description": "Full system access", "hierarchy": 100},
        "admin": {"description": "Organization admin", "hierarchy": 90},
        "manager": {"description": "Team manager", "hierarchy": 80},
        "supervisor": {"description": "Customer service supervisor", "hierarchy": 70},
        "agent": {"description": "Customer service agent", "hierarchy": 50},
        "kbase": {"description": "Knowledge base editor", "hierarchy": 60},
        "auditor": {"description": "System auditor", "hierarchy": 40},
        "viewer": {"description": "Read-only access", "hierarchy": 10},
    }


class UserRole(Base):
    """User-Role association with additional context."""

    __tablename__ = "user_roles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), primary_key=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id"), primary_key=True
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Relationships
    user = relationship("User", back_populates="user_roles", foreign_keys=[user_id])
    role = relationship("Role", back_populates="user_roles", lazy="joined")
    assigner = relationship("User", foreign_keys=[assigned_by], lazy="joined")

    def is_current(self) -> bool:
        """Return True when this assignment is active and has not expired."""
        if not self.is_active:
            return False
        if self.expires_at is None:
            return True
        expires_at = self.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        return expires_at > datetime.now(UTC)

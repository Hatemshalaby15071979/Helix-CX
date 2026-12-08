"""Customer model with pgvector embedding for RAG."""

import uuid
from datetime import UTC, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Customer(Base):
    """Customer model with RAG embedding support."""

    __tablename__ = "customers"

    __table_args__ = (
        Index("ix_customers_tenant_phone", "tenant_id", "phone"),
        UniqueConstraint("tenant_id", "id", name="uq_customers_tenant_id_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )

    # Customer info
    name: Mapped[str] = mapped_column(String(255), nullable=True)

    # Contact info
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # RAG embedding. 768 dimensions is the measured output of
    # nomic-embed-text:latest (see scripts/audit/evidence/embedding_provider_probe.json).
    # EMBEDDING_DIMENSIONS must stay in sync with this value.
    embedding: Mapped[Any | None] = mapped_column(Vector(768), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    embedding_model_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Customer metadata
    # individual, business, VIP, etc.
    customer_type: Mapped[str] = mapped_column(String(50), default="individual")
    business_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # bronze, silver, gold, platinum
    loyalty_tier: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Communication preferences
    preferred_language: Mapped[str] = mapped_column(String(10), default="ar")  # 'ar', 'en'
    # voice, chat, email, etc.
    preferred_channel: Mapped[str] = mapped_column(String(50), default="chat")
    time_zone: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Status and demographics
    status: Mapped[str] = mapped_column(String(20), default="active")  # active, inactive, blocked
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Additional metadata
    custom_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)

    # Relationships
    tenant = relationship("Tenant", back_populates="customers")
    conversations = relationship(
        "Conversation", back_populates="customer", cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict:
        """Convert model to dictionary for API response."""
        result = {}
        for key, value in self.__dict__.items():
            if not key.startswith("_"):
                if key == "custom_metadata":
                    # Rename back to 'metadata' for API consistency
                    result["metadata"] = value
                elif hasattr(value, "isoformat"):
                    result[key] = value.isoformat()
                elif key == "id":
                    result[key] = str(value)
                else:
                    result[key] = value
        return result

    def get_full_name(self) -> str:
        """Get customer's full name."""
        if self.first_name and self.last_name:
            return f"{self.first_name} {self.last_name}"
        return self.first_name or self.last_name or self.business_name or "Unknown"

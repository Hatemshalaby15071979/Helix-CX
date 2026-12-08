"""Consent record (R12-B).

One row per (tenant, customer, purpose). A consent can be granted or withdrawn;
withdrawal keeps the row so the history of the decision survives, which is what
an accountability check asks for. Consent is captured by the operator CLI
``python -m app.services.dsr consent``; there is no public endpoint.

This is a record-keeping table, not a legal conclusion: whether a given purpose
needs consent at all is a question for local counsel (see
``docs/compliance/OBLIGATIONS_MATRIX.md``).
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ConsentStatus:
    """Allowed consent states (plain constants, no DB enum)."""

    GRANTED = "granted"
    WITHDRAWN = "withdrawn"
    ALL = (GRANTED, WITHDRAWN)


class ConsentRecord(Base):
    """A data subject's consent decision for one processing purpose."""

    __tablename__ = "consent_records"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "customer_id", "purpose", name="uq_consent_tenant_customer_purpose"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_consent_records_tenant_customer_id",
            ondelete="CASCADE",
        ),
        Index("ix_consent_tenant_customer", "tenant_id", "customer_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    purpose: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default=ConsentStatus.GRANTED, nullable=False)
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # How the decision was captured (e.g. "pilot-consent-form-v1") and any
    # free-text reference the operator wants to keep. No document is stored here.
    source: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

"""Data-subject request ledger (R12-B).

Every export or erasure run appends one row. The row is what makes a second
erasure a no-op and what an auditor reads to see that a request was handled,
when, by whom, and with what counts. It holds no personal content itself.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class DsrKind:
    """Request kinds."""

    EXPORT = "export"
    ERASE = "erase"


class DsrStatus:
    """Request outcomes."""

    COMPLETED = "completed"
    NOOP = "noop"
    DRY_RUN = "dry_run"
    BLOCKED_LEGAL_HOLD = "blocked_legal_hold"
    NOT_FOUND = "not_found"


class DsrRequest(Base):
    """One handled data-subject request."""

    __tablename__ = "dsr_requests"

    __table_args__ = (Index("ix_dsr_tenant_customer_kind", "tenant_id", "customer_id", "kind"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    # Deliberately not a foreign key: the ledger must outlive a deleted customer
    # row and must never cascade away the record that a request happened.
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    counts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    requested_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

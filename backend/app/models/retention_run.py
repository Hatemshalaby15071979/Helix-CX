"""Audit records for voice retention runs (G7).

``RetentionRun`` is global and holds counts only — no customer content.
``RetentionRunTenant`` carries the per-tenant breakdown and is RLS-protected
like other tenant-owned tables; the worker inserts it under verified tenant
context.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class RetentionRunStatus:
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    HELD = "held"  # R9-C: legal hold refused every delete/scrub in this run


class _RunCounts:
    sessions_deleted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    messages_deleted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    checkpoints_deleted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    audio_files_deleted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    outbox_dispatches_deleted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class RetentionRun(_RunCounts, Base):
    __tablename__ = "retention_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    window_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, unique=True
    )
    cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=RetentionRunStatus.RUNNING
    )
    worker_id: Mapped[str] = mapped_column(String(80), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RetentionRunTenant(_RunCounts, Base):
    __tablename__ = "retention_run_tenants"

    __table_args__ = (Index("ix_retention_run_tenant_run", "run_id", "tenant_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("retention_runs.id"), nullable=False
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    finished_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


__all__ = ["RetentionRun", "RetentionRunStatus", "RetentionRunTenant"]

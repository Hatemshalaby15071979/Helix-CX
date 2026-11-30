"""Phase 4.2.9: durable graph-resume dispatch outbox.

Creates ``resume_dispatches`` with a unique per-approval key so a decision and
its resume event commit atomically and duplicates collapse.

Revision ID: c1d2e3f4a5b6
Revises: a9b7c3d1e4f2
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import ForeignKey

from alembic import op

revision: str = "c1d2e3f4a5b6"
down_revision: str | None = "a9b7c3d1e4f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    op.create_table(
        "resume_dispatches",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), ForeignKey("tenants.id"), nullable=False),
        sa.Column("approval_id", sa.UUID(), ForeignKey("approvals.id"), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("turn_index", sa.Integer(), nullable=False),
        sa.Column("execution_thread", sa.String(length=255), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False, unique=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_id", sa.String(length=100), nullable=True),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("uq_resume_dispatch_approval", "resume_dispatches", ["tenant_id", "approval_id"], unique=True)
    op.create_index("ix_resume_dispatch_claim", "resume_dispatches", ["status", "next_attempt_at"], unique=False)
    if dialect == "postgresql":
        # FOR UPDATE SKIP LOCKED requires no special index beyond the claim idx.
        pass


def downgrade() -> None:
    op.drop_index("ix_resume_dispatch_claim", table_name="resume_dispatches")
    op.drop_index("uq_resume_dispatch_approval", table_name="resume_dispatches")
    op.drop_table("resume_dispatches")

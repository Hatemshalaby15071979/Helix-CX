"""G22: mark approval and interaction rows as content-scrubbed.

Revision ID: 2f3b4c5d6e7a
Revises: 61e1c21fed6f
Create Date: 2026-12-04

Rows are kept; only a nullable marker timestamp is added. The scrub job sets it
when it blanks content columns, which makes a second run idempotent.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "2f3b4c5d6e7a"
down_revision: str | None = "61e1c21fed6f"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column("approvals", sa.Column("scrubbed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "interactions", sa.Column("scrubbed_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("interactions", "scrubbed_at")
    op.drop_column("approvals", "scrubbed_at")

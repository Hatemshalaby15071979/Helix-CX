"""Add outbox_dispatches_deleted to retention_runs and retention_run_tenants.

Revision ID: 61e1c21fed6f
Revises: c7d8e9f0a1b2
Create Date: 2025-01-15 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "61e1c21fed6f"
down_revision = "c7d8e9f0a1b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add outbox_dispatches_deleted column to retention_runs
    op.add_column(
        "retention_runs",
        sa.Column(
            "outbox_dispatches_deleted",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )

    # Add outbox_dispatches_deleted column to retention_run_tenants
    op.add_column(
        "retention_run_tenants",
        sa.Column(
            "outbox_dispatches_deleted",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )


def downgrade() -> None:
    # Remove outbox_dispatches_deleted column from retention_run_tenants
    op.drop_column("retention_run_tenants", "outbox_dispatches_deleted")

    # Remove outbox_dispatches_deleted column from retention_runs
    op.drop_column("retention_runs", "outbox_dispatches_deleted")

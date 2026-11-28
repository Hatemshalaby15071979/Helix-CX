"""p4 b3 support cases

Creates ``support_cases``, the durable record behind the ``get_customer_cases``,
``create_support_case`` and ``update_support_case`` tools. The two write tools
stay disabled until approval-bound execution (Phase 6) is verified, but the
table they write to exists now so the read tool is not a stub.

Revision ID: 7c596bf3621a
Revises: dbc187cb14cf
Create Date: 2026-11-27 16:16:46.305801

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7c596bf3621a"
down_revision: str | None = "dbc187cb14cf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "support_cases",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("customer_id", sa.UUID(), nullable=True),
        sa.Column("conversation_id", sa.UUID(), nullable=True),
        sa.Column("case_number", sa.String(length=32), nullable=False),
        sa.Column("subject", sa.String(length=500), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("priority", sa.String(length=20), nullable=False),
        sa.Column("resolution", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("assigned_to", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_support_cases_tenant_id_tenants"
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name="fk_support_cases_customer_id_customers"
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name="fk_support_cases_conversation_id_conversations",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_support_cases_created_by_users"
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to"], ["users.id"], name="fk_support_cases_assigned_to_users"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "case_number", name="uq_support_cases_tenant_number"),
    )
    op.create_index(
        "ix_support_cases_tenant_customer",
        "support_cases",
        ["tenant_id", "customer_id"],
        unique=False,
    )
    op.create_index(
        "ix_support_cases_tenant_status", "support_cases", ["tenant_id", "status"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_support_cases_tenant_status", table_name="support_cases")
    op.drop_index("ix_support_cases_tenant_customer", table_name="support_cases")
    op.drop_table("support_cases")

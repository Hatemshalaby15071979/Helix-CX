"""R12-B: consent records and the data-subject request ledger.

Two new tenant tables:

* ``consent_records`` — one row per (tenant, customer, purpose), the
  accountability record for a consent decision.
* ``dsr_requests`` — one row per handled export/erasure request; makes a
  second erasure a no-op and gives an auditor a trail.

Both are tenant tables and get the same fail-closed RLS policy as every other
tenant table. The policy is PostgreSQL-only; SQLite test databases skip it and
rely on the explicit ``tenant_id`` predicate in every query.

Revision ID: 3a4b5c6d7e8f
Revises: 2f3b4c5d6e7a
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "3a4b5c6d7e8f"
down_revision: str | None = "2f3b4c5d6e7a"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _tenant_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}")
    op.execute(
        f"CREATE POLICY tenant_isolation_{table} ON {table} "
        "USING (tenant_id = app.current_tenant_id()) "
        "WITH CHECK (tenant_id = app.current_tenant_id())"
    )


def _drop_tenant_rls(table: str) -> None:
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}")
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.create_table(
        "consent_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("purpose", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="granted"),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "customer_id", "purpose", name="uq_consent_tenant_customer_purpose"
        ),
    )
    op.create_index("ix_consent_tenant_customer", "consent_records", ["tenant_id", "customer_id"])

    op.create_table(
        "dsr_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("dry_run", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("counts", sa.JSON(), nullable=True),
        sa.Column("requested_by", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_dsr_tenant_customer_kind", "dsr_requests", ["tenant_id", "customer_id", "kind"]
    )

    if op.get_bind().dialect.name == "postgresql":
        _tenant_rls("consent_records")
        _tenant_rls("dsr_requests")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        _drop_tenant_rls("dsr_requests")
        _drop_tenant_rls("consent_records")
    op.drop_index("ix_dsr_tenant_customer_kind", table_name="dsr_requests")
    op.drop_table("dsr_requests")
    op.drop_index("ix_consent_tenant_customer", table_name="consent_records")
    op.drop_table("consent_records")

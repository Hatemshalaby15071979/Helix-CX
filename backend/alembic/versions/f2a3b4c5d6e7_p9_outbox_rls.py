"""Phase 9: apply tenant RLS to the resume-dispatch outbox.

The outbox was created without tenant policies. This migration closes that gap
for normal application requests. The background dispatcher must run with a
dedicated outbox role or set tenant context per claim (documented in the
operations runbook); superusers bypass RLS as before.

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f2a3b4c5d6e7"
down_revision: str | None = "e1f2a3b4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE resume_dispatches ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE resume_dispatches FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation_resume_dispatches ON resume_dispatches")
    op.execute(
        "CREATE POLICY tenant_isolation_resume_dispatches ON resume_dispatches "
        "USING (tenant_id = app.current_tenant_id()) "
        "WITH CHECK (tenant_id = app.current_tenant_id())"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP POLICY IF EXISTS tenant_isolation_resume_dispatches ON resume_dispatches")
    op.execute("ALTER TABLE resume_dispatches NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE resume_dispatches DISABLE ROW LEVEL SECURITY")

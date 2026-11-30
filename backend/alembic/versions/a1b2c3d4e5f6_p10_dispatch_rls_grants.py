"""Phase 10: runtime DML grants for the RLS-protected resume outbox.

Revision ID: a1b2c3d4e5f6
Revises: f2a3b4c5d6e7
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | None = "f2a3b4c5d6e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = ("helix_runtime", "helix_runtime_test")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("GRANT USAGE ON SCHEMA public, app TO helix_runtime, helix_runtime_test")
    op.execute(
        "GRANT EXECUTE ON FUNCTION app.current_tenant_id() TO helix_runtime, helix_runtime_test"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON resume_dispatches "
        "TO helix_runtime, helix_runtime_test"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(
        "REVOKE SELECT, INSERT, UPDATE, DELETE ON resume_dispatches "
        "FROM helix_runtime, helix_runtime_test"
    )

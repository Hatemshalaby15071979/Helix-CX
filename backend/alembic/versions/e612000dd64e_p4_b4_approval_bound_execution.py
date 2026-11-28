"""p4 b4 approval bound execution

Binds an approval to the exact action it authorises:

* ``tool_name`` / ``tool_parameters`` — the payload that will run;
* ``action_fingerprint`` — SHA-256 of the canonical payload, so a modified
  payload no longer matches its approval;
* ``expires_at`` — absolute expiry, computed at request time;
* ``executed_at`` / ``execution_interaction_id`` — the replay guard and the
  interaction the execution produced;
* ``before_state`` / ``after_state`` — what changed, for the audit trail.

``tool_parameters`` is added with a server default and then tightened, so the
migration works on a database that already contains approvals.

Revision ID: e612000dd64e
Revises: 7c596bf3621a
Create Date: 2026-11-27 16:23:31.734668

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e612000dd64e"
down_revision: str | None = "7c596bf3621a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    dialect_name = op.get_bind().dialect.name

    op.add_column("approvals", sa.Column("tool_name", sa.String(length=100), nullable=True))
    op.add_column(
        "approvals",
        sa.Column(
            "tool_parameters",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'::json") if dialect_name == "postgresql" else sa.text("'{}'"),
        ),
    )
    op.add_column("approvals", sa.Column("action_fingerprint", sa.String(length=64), nullable=True))
    op.add_column("approvals", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("approvals", sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("approvals", sa.Column("execution_interaction_id", sa.UUID(), nullable=True))
    op.add_column("approvals", sa.Column("before_state", sa.JSON(), nullable=True))
    op.add_column("approvals", sa.Column("after_state", sa.JSON(), nullable=True))

    # Remove server_default - use batch mode for SQLite, regular alter for PostgreSQL
    if dialect_name == "sqlite":
        with op.batch_alter_table("approvals") as batch_op:
            batch_op.alter_column("tool_parameters", server_default=None)
            batch_op.create_foreign_key(
                "fk_approvals_execution_interaction_id_interactions",
                "interactions",
                ["execution_interaction_id"],
                ["id"],
            )
            batch_op.create_index(
                "ix_approvals_tenant_fingerprint",
                ["tenant_id", "action_fingerprint"],
            )
    else:
        op.alter_column("approvals", "tool_parameters", server_default=None)
        op.create_foreign_key(
            "fk_approvals_execution_interaction_id_interactions",
            "approvals",
            "interactions",
            ["execution_interaction_id"],
            ["id"],
        )
        op.create_index(
            "ix_approvals_tenant_fingerprint",
            "approvals",
            ["tenant_id", "action_fingerprint"],
            unique=False,
        )


def downgrade() -> None:
    dialect_name = op.get_bind().dialect.name

    if dialect_name == "sqlite":
        with op.batch_alter_table("approvals") as batch_op:
            batch_op.drop_index("ix_approvals_tenant_fingerprint")
            batch_op.drop_constraint("fk_approvals_execution_interaction_id_interactions", type_="foreignkey")
            batch_op.drop_column("after_state")
            batch_op.drop_column("before_state")
            batch_op.drop_column("execution_interaction_id")
            batch_op.drop_column("executed_at")
            batch_op.drop_column("expires_at")
            batch_op.drop_column("action_fingerprint")
            batch_op.drop_column("tool_parameters")
            batch_op.drop_column("tool_name")
    else:
        op.drop_index("ix_approvals_tenant_fingerprint", table_name="approvals")
        op.drop_constraint(
            "fk_approvals_execution_interaction_id_interactions", "approvals", type_="foreignkey"
        )
        op.drop_column("approvals", "after_state")
        op.drop_column("approvals", "before_state")
        op.drop_column("approvals", "execution_interaction_id")
        op.drop_column("approvals", "executed_at")
        op.drop_column("approvals", "expires_at")
        op.drop_column("approvals", "action_fingerprint")
        op.drop_column("approvals", "tool_parameters")
        op.drop_column("approvals", "tool_name")

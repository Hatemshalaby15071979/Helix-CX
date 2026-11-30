"""Phase 4.2.8: database-bound approval ownership.

Binds each agent approval to the conversation and graph execution thread it
belongs to, with a tenant-aware composite FK so an approval cannot reference a
conversation owned by another tenant. Columns are nullable to preserve legacy
and non-agent approval records.

Revision ID: a9b7c3d1e4f2
Revises: f4d2a1e6b3c8
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a9b7c3d1e4f2"
down_revision: str | None = "f4d2a1e6b3c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name

    # Composite FK needs a matching unique key on the referenced columns.
    # conversations.id is already a PK, but a two-column FK requires a
    # two-column unique constraint.
    if dialect == "postgresql":
        op.execute(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'uq_conversations_tenant_id'
                ) THEN
                    ALTER TABLE conversations
                    ADD CONSTRAINT uq_conversations_tenant_id UNIQUE (tenant_id, id);
                END IF;
            END $$;
            """
        )
    else:
        with op.batch_alter_table("conversations") as batch_op:
            batch_op.create_unique_constraint("uq_conversations_tenant_id", ["tenant_id", "id"])

    op.add_column("approvals", sa.Column("conversation_id", sa.UUID(), nullable=True))
    op.add_column("approvals", sa.Column("execution_thread", sa.String(length=255), nullable=True))

    if dialect == "postgresql":
        op.execute(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'fk_approvals_tenant_conversation'
                ) THEN
                    ALTER TABLE approvals
                    ADD CONSTRAINT fk_approvals_tenant_conversation
                    FOREIGN KEY (tenant_id, conversation_id)
                    REFERENCES conversations (tenant_id, id);
                END IF;
            END $$;
            """
        )
        op.create_index("ix_approvals_conversation", "approvals", ["tenant_id", "conversation_id"], unique=False)
    else:
        with op.batch_alter_table("approvals") as batch_op:
            batch_op.create_foreign_key(
                "fk_approvals_tenant_conversation",
                "conversations",
                ["tenant_id", "conversation_id"],
                ["tenant_id", "id"],
            )
            batch_op.create_index(
                "ix_approvals_conversation", ["tenant_id", "conversation_id"], unique=False
            )


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.drop_index("ix_approvals_conversation", table_name="approvals")
        op.execute("ALTER TABLE approvals DROP CONSTRAINT IF EXISTS fk_approvals_tenant_conversation")
    else:
        with op.batch_alter_table("approvals") as batch_op:
            batch_op.drop_index("ix_approvals_conversation")
            batch_op.drop_constraint("fk_approvals_tenant_conversation", type_="foreignkey")
    op.drop_column("approvals", "execution_thread")
    op.drop_column("approvals", "conversation_id")
    if dialect == "postgresql":
        op.execute("ALTER TABLE conversations DROP CONSTRAINT IF EXISTS uq_conversations_tenant_id")
    else:
        with op.batch_alter_table("conversations") as batch_op:
            batch_op.drop_constraint("uq_conversations_tenant_id", type_="unique")

"""Phase 6: short-lived single-use voice connection tickets.

Revision ID: e1f2a3b4c5d6
Revises: d7e8f9a0b1c2
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e1f2a3b4c5d6"
down_revision: str | None = "d7e8f9a0b1c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    op.create_table(
        "voice_connection_tickets",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("actor_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("voice_session_id", sa.UUID(), sa.ForeignKey("voice_sessions.id"), nullable=False),
        sa.Column("conversation_id", sa.UUID(), sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_voice_ticket_expires", "voice_connection_tickets", ["expires_at"], unique=False)
    if dialect == "postgresql":
        op.execute("ALTER TABLE voice_connection_tickets ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE voice_connection_tickets FORCE ROW LEVEL SECURITY")
        op.execute("DROP POLICY IF EXISTS tenant_isolation_voice_tickets ON voice_connection_tickets")
        op.execute(
            "CREATE POLICY tenant_isolation_voice_tickets ON voice_connection_tickets "
            "USING (tenant_id = app.current_tenant_id()) "
            "WITH CHECK (tenant_id = app.current_tenant_id())"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS tenant_isolation_voice_tickets ON voice_connection_tickets")
    op.drop_index("ix_voice_ticket_expires", table_name="voice_connection_tickets")
    op.drop_table("voice_connection_tickets")

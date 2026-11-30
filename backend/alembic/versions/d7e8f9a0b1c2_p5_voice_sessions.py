"""Phase 5: voice session persistence.

Creates ``voice_sessions`` with tenant/conversation/actor binding and lifecycle
state. RLS is applied on PostgreSQL like other tenant-owned tables.

Revision ID: d7e8f9a0b1c2
Revises: c1d2e3f4a5b6
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d7e8f9a0b1c2"
down_revision: str | None = "c1d2e3f4a5b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    op.create_table(
        "voice_sessions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("conversation_id", sa.UUID(), sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("actor_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="created"),
        sa.Column("language", sa.String(10), nullable=False, server_default="ar"),
        sa.Column("stt_provider", sa.String(40), nullable=False, server_default="disabled"),
        sa.Column("tts_provider", sa.String(40), nullable=False, server_default="disabled"),
        sa.Column("data_region", sa.String(80), nullable=False, server_default=""),
        sa.Column("retention_policy", sa.String(120), nullable=False, server_default=""),
        sa.Column("current_turn", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("turn_id", sa.UUID(), nullable=False),
        sa.Column("generation_id", sa.UUID(), nullable=False),
        sa.Column("transcription_status", sa.String(20), nullable=False, server_default="idle"),
        sa.Column("response_status", sa.String(20), nullable=False, server_default="idle"),
        sa.Column("cancellation_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_reason", sa.String(80), nullable=True),
        sa.Column("error_code", sa.String(80), nullable=True),
    )
    op.create_index("ix_voice_sessions_tenant_status", "voice_sessions", ["tenant_id", "status"], unique=False)
    op.create_index("ix_voice_sessions_conversation", "voice_sessions", ["tenant_id", "conversation_id"], unique=False)
    if dialect == "postgresql":
        op.execute("ALTER TABLE voice_sessions ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE voice_sessions FORCE ROW LEVEL SECURITY")
        op.execute("DROP POLICY IF EXISTS tenant_isolation_voice_sessions ON voice_sessions")
        op.execute(
            "CREATE POLICY tenant_isolation_voice_sessions ON voice_sessions "
            "USING (tenant_id = app.current_tenant_id()) "
            "WITH CHECK (tenant_id = app.current_tenant_id())"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS tenant_isolation_voice_sessions ON voice_sessions")
    op.drop_index("ix_voice_sessions_conversation", table_name="voice_sessions")
    op.drop_index("ix_voice_sessions_tenant_status", table_name="voice_sessions")
    op.drop_table("voice_sessions")

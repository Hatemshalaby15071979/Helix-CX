"""G7: voice retention audit, audio artifacts and tenant enumeration.

Adds the two audit tables and the audio-artifact index used by the retention
worker, with RLS on tenant-owned rows. Tenant ids are enumerated through a
narrow SECURITY DEFINER function owned by postgres: the worker neither reads
``tenants`` directly nor bypasses RLS.

Revision ID: c7d8e9f0a1b2
Revises: b2c3d4e5f6a7
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c7d8e9f0a1b2"
down_revision: str | None = "b2c3d4e5f6a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUNTIME_ROLE = "helix_runtime"
TEST_ROLE = "helix_runtime_test"

_COUNTS = (
    ("sessions_deleted", 0),
    ("messages_deleted", 0),
    ("checkpoints_deleted", 0),
    ("audio_files_deleted", 0),
    ("failures", 0),
)


def _test_role_sql(statement: str) -> str:
    return f"""
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{TEST_ROLE}') THEN
            {statement};
        END IF;
    END $$;
    """


def upgrade() -> None:
    op.create_table(
        "voice_audio_artifacts",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column(
            "session_id",
            sa.UUID(),
            sa.ForeignKey("voice_sessions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("storage_key", sa.String(512), nullable=False),
        sa.Column("state", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_voice_audio_artifact_tenant_session",
        "voice_audio_artifacts",
        ["tenant_id", "session_id"],
        unique=True,
    )
    op.create_index(
        "ix_voice_audio_artifact_tenant_created",
        "voice_audio_artifacts",
        ["tenant_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "retention_runs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="running"),
        sa.Column("worker_id", sa.String(80), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *[
            sa.Column(name, sa.Integer(), nullable=False, server_default=str(default))
            for name, default in _COUNTS
        ],
        sa.UniqueConstraint("window_start", name="uq_retention_runs_window"),
    )

    op.create_table(
        "retention_run_tenants",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("run_id", sa.UUID(), sa.ForeignKey("retention_runs.id"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        *[
            sa.Column(name, sa.Integer(), nullable=False, server_default=str(default))
            for name, default in _COUNTS
        ],
    )
    op.create_index(
        "ix_retention_run_tenant_run",
        "retention_run_tenants",
        ["run_id", "tenant_id"],
        unique=False,
    )

    if op.get_bind().dialect.name != "postgresql":
        return

    for table in ("voice_audio_artifacts", "retention_run_tenants"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation_{table} ON {table} "
            "USING (tenant_id = app.current_tenant_id()) "
            "WITH CHECK (tenant_id = app.current_tenant_id())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {RUNTIME_ROLE}")
        op.execute(
            _test_role_sql(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {TEST_ROLE}")
        )

    op.execute(f"GRANT SELECT, INSERT, UPDATE ON retention_runs TO {RUNTIME_ROLE}")
    op.execute(_test_role_sql(f"GRANT SELECT, INSERT, UPDATE ON retention_runs TO {TEST_ROLE}"))

    # Narrow, auditable tenant enumeration. The worker has no direct SELECT on
    # public.tenants and never uses BYPASSRLS or session_replication_role.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.retention_tenant_ids()
        RETURNS TABLE (id uuid)
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$ SELECT id FROM public.tenants $$;
        """
    )
    op.execute("ALTER FUNCTION app.retention_tenant_ids() OWNER TO postgres")
    op.execute("REVOKE ALL ON FUNCTION app.retention_tenant_ids() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION app.retention_tenant_ids() TO {RUNTIME_ROLE}")
    op.execute(
        _test_role_sql(f"GRANT EXECUTE ON FUNCTION app.retention_tenant_ids() TO {TEST_ROLE}")
    )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP FUNCTION IF EXISTS app.retention_tenant_ids()")
        for table in ("voice_audio_artifacts", "retention_run_tenants"):
            op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}")
    op.drop_index("ix_retention_run_tenant_run", table_name="retention_run_tenants")
    op.drop_table("retention_run_tenants")
    op.drop_table("retention_runs")
    op.drop_index("ix_voice_audio_artifact_tenant_created", table_name="voice_audio_artifacts")
    op.drop_index("ix_voice_audio_artifact_tenant_session", table_name="voice_audio_artifacts")
    op.drop_table("voice_audio_artifacts")

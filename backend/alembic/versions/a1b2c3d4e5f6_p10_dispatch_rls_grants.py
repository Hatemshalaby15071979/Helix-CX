"""Phase 10: runtime DML grants for the RLS-protected resume outbox.

Revision ID: a1b2c3d4e5f6
Revises: f2a3b4c5d6e7

The production runtime role (``helix_runtime``) is mandatory. The test-only
role (``helix_runtime_test``) is granted only when an operator has already
provisioned it; migrations never create roles.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | None = "f2a3b4c5d6e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUNTIME_ROLE = "helix_runtime"
TEST_ROLE = "helix_runtime_test"


def _require_runtime_role_sql() -> str:
    """Fail with a readable message instead of a raw ProgrammingError."""
    return f"""
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{RUNTIME_ROLE}') THEN
            RAISE EXCEPTION 'required PostgreSQL role "{RUNTIME_ROLE}" does not exist; create it before running migrations (see docs/DEPLOYMENT.md, "Production migrations")';
        END IF;
    END $$;
    """


def _test_role_sql(statement: str) -> str:
    """Execute ``statement`` only when the optional test role exists."""
    return f"""
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{TEST_ROLE}') THEN
            {statement};
        END IF;
    END $$;
    """


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(_require_runtime_role_sql())

    op.execute(f"GRANT USAGE ON SCHEMA public, app TO {RUNTIME_ROLE}")
    op.execute(f"GRANT EXECUTE ON FUNCTION app.current_tenant_id() TO {RUNTIME_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON resume_dispatches TO {RUNTIME_ROLE}")

    op.execute(_test_role_sql(f"GRANT USAGE ON SCHEMA public, app TO {TEST_ROLE}"))
    op.execute(_test_role_sql(f"GRANT EXECUTE ON FUNCTION app.current_tenant_id() TO {TEST_ROLE}"))
    op.execute(
        _test_role_sql(f"GRANT SELECT, INSERT, UPDATE, DELETE ON resume_dispatches TO {TEST_ROLE}")
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(_require_runtime_role_sql())

    op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON resume_dispatches FROM {RUNTIME_ROLE}")
    op.execute(
        _test_role_sql(
            f"REVOKE SELECT, INSERT, UPDATE, DELETE ON resume_dispatches FROM {TEST_ROLE}"
        )
    )

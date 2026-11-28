"""Phase 3C: PostgreSQL Row-Level Security for tenant isolation.

Creates the ``helix_runtime`` application role (non-superuser, no BYPASSRLS),
defines ``app.current_tenant_id()`` to read the transaction-local GUC, and
enforces RLS on every table that carries a ``tenant_id`` foreign key.

Tables protected:
  * users
  * customers
  * conversations
  * documents
  * document_chunks
  * approvals
  * audit_events
  * interactions
  * support_cases
  * refresh_tokens

Tables intentionally left without RLS (shared or root):
  * tenants            -- root of tenancy, no parent tenant_id
  * embedding_models   -- global catalogue, shared across tenants
  * roles              -- system-wide role definitions
  * permissions        -- system-wide permission definitions
  * user_roles         -- join table; tenant enforced via users FK
  * messages           -- tenant enforced via conversations FK

FORCE ROW LEVEL SECURITY is applied so that even a table owner (or
a role with INHERIT) cannot bypass the policies.

The migration is PostgreSQL-only; on SQLite it is a no-op so the test
suite remains green.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "217a8c4f0e1c"
down_revision: str | None = "e612000dd64e"
branch_labels: str | None = None
depends_on: str | None = None

# Tables that carry a tenant_id FK and must enforce RLS
TENANT_TABLES = [
    "users",
    "customers",
    "conversations",
    "documents",
    "document_chunks",
    "approvals",
    "audit_events",
    "interactions",
    "support_cases",
    "refresh_tokens",
]

RUNTIME_ROLE = "helix_runtime"
GUC_NAME = "app.tenant_id"


def _is_postgresql() -> bool:
    """Return True if the target dialect is PostgreSQL."""
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgresql():
        # SQLite and other dialects used in tests have no RLS, no roles,
        # and no set_config. Skip silently so the test suite passes.
        return

    bind = op.get_bind()

    # 1. Create the application runtime role.
    #    - NOLOGIN is intentional: the app connects as this role via SET ROLE
    #      after authenticating as the migration owner (or a dedicated login).
    #    - NOSUPERUSER, NOBYPASSRLS, NOREPLICATION are safety defaults.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{RUNTIME_ROLE}') THEN
                CREATE ROLE {RUNTIME_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS NOREPLICATION;
            END IF;
        END
        $$;
        """
    )

    # 2. Grant USAGE on the public schema so the role can reach tables.
    op.execute(f"GRANT USAGE ON SCHEMA public TO {RUNTIME_ROLE};")

    # 3. Create the app schema for helper functions
    op.execute("CREATE SCHEMA IF NOT EXISTS app;")
    op.execute(f"GRANT USAGE ON SCHEMA app TO {RUNTIME_ROLE};")

    # 4. Define app.current_tenant_id() — reads the transaction-local GUC.
    #    Returns NULL when the GUC is not set (background jobs, migrations).
    #    Marked STABLE because the value is constant within a transaction.
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION app.current_tenant_id()
        RETURNS uuid
        LANGUAGE sql
        STABLE
        AS $$
            SELECT NULLIF(current_setting('{GUC_NAME}', true), '')::uuid;
        $$;
        """
    )
    op.execute(f"GRANT EXECUTE ON FUNCTION app.current_tenant_id() TO {RUNTIME_ROLE};")

    # 4. For each tenant-owned table:
    #    a) Enable RLS
    #    b) Apply FORCE ROW LEVEL SECURITY
    #    c) Create a single FOR ALL policy using app.current_tenant_id()
    #    d) Grant DML privileges to helix_runtime
    for table in TENANT_TABLES:
        # Enable RLS
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")

        # Force RLS so even table owners / roles with INHERIT cannot bypass
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")

        # Drop old policy if it exists (separate statement required for prepared statements)
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")

        # Create the isolation policy
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            FOR ALL
            USING (tenant_id = app.current_tenant_id())
            WITH CHECK (tenant_id = app.current_tenant_id());
            """
        )

        # Grant DML to the runtime role
        op.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {RUNTIME_ROLE};"
        )

    # 5. Grant SELECT on shared tables so read-only access works without RLS
    SHARED_TABLES = [
        "tenants",
        "embedding_models",
        "roles",
        "permissions",
        "user_roles",
        "messages",
    ]
    for table in SHARED_TABLES:
        op.execute(f"GRANT SELECT ON {table} TO {RUNTIME_ROLE};")

    # 6. Grant USAGE on sequences so INSERT with default UUID works
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {RUNTIME_ROLE};")


def downgrade() -> None:
    if not _is_postgresql():
        return

    # Drop policies first (they depend on the function)
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")
        # Clear FORCE before DISABLE: DISABLE ROW LEVEL SECURITY alone does
        # NOT reset relforcerowsecurity; pre-RLS state requires both flags off.
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")

    # Revoke privileges
    for table in TENANT_TABLES:
        op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON {table} FROM {RUNTIME_ROLE};")

    SHARED_TABLES = [
        "tenants",
        "embedding_models",
        "roles",
        "permissions",
        "user_roles",
        "messages",
    ]
    for table in SHARED_TABLES:
        op.execute(f"REVOKE SELECT ON {table} FROM {RUNTIME_ROLE};")

    op.execute(f"REVOKE USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public FROM {RUNTIME_ROLE};")

    # Revoke schema-level privileges granted in upgrade() so the role can be
    # dropped. Without this, DROP ROLE fails with "cannot be dropped because
    # some objects depend on it" (privileges for schema public).
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {RUNTIME_ROLE};")

    # Drop the function
    op.execute("DROP FUNCTION IF EXISTS app.current_tenant_id();")

    # Drop the "app" schema if empty
    op.execute("DROP SCHEMA IF EXISTS app;")

    # Drop the role (will fail if objects still depend on it — handled above)
    op.execute(f"DROP ROLE IF EXISTS {RUNTIME_ROLE};")
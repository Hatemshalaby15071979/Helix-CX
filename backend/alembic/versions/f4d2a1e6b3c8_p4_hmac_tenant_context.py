"""Phase 4.2.7: HMAC-authenticated tenant context for RLS.

Replaces the spoofable mutable-GUC tenant identity with an HMAC-authenticated
one. ``app.current_tenant_id()`` becomes a SECURITY DEFINER verifier that reads
``app.tenant_id`` + ``app.tenant_token`` and returns the tenant id ONLY when the
token is a valid HMAC-SHA256 of the tenant id under a secret the runtime role
cannot read. Business-table policies keep the same function name and are
therefore secured automatically; checkpoint-table policies are migrated from
raw ``current_setting`` to the verifier.

The signing secret is provisioned from the TENANT_CONTEXT_HMAC_SECRET env var
(hex-encoded, >=32 bytes). The dev default MUST match
``app.db.tenant_hmac.DEV_TENANT_CONTEXT_HMAC_SECRET_HEX``.

PostgreSQL-only; on SQLite this is a no-op so the test suite stays green.
"""

from __future__ import annotations

import os

from alembic import op

revision: str = "f4d2a1e6b3c8"
down_revision: str | None = "217a8c4f0e1c"
branch_labels: str | None = None
depends_on: str | None = None

# Must match app.db.tenant_hmac.DEV_TENANT_CONTEXT_HMAC_SECRET_HEX.
DEV_SECRET_HEX = "c907171a9e308afcd314c7adddf9e8c50a4fdc2ccfe38cfe82886d6a787b23e4"

CHECKPOINT_TABLES = ["checkpoints", "checkpoint_writes", "checkpoint_blobs"]
# The production runtime role is mandatory. The test-only role is granted only
# when an operator has already provisioned it; migrations never create roles.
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


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _secret_hex() -> str:
    return (os.environ.get("TENANT_CONTEXT_HMAC_SECRET") or "").strip() or DEV_SECRET_HEX


def upgrade() -> None:
    if not _is_postgresql():
        return

    op.execute(_require_runtime_role_sql())
    secret_hex = _secret_hex()

    # 1. pgcrypto provides public.hmac().
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")

    # 2. Protected secret table — no grants to runtime roles.
    op.execute("CREATE SCHEMA IF NOT EXISTS app;")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.tenant_auth_secret (
            id smallint PRIMARY KEY,
            secret bytea NOT NULL
        );
        """
    )
    op.execute(
        f"INSERT INTO app.tenant_auth_secret(id, secret) VALUES (1, decode('{secret_hex}', 'hex')) "
        "ON CONFLICT (id) DO UPDATE SET secret = EXCLUDED.secret;"
    )
    op.execute("REVOKE ALL ON app.tenant_auth_secret FROM PUBLIC;")
    op.execute(f"REVOKE ALL ON app.tenant_auth_secret FROM {RUNTIME_ROLE};")
    op.execute(_test_role_sql(f"REVOKE ALL ON app.tenant_auth_secret FROM {TEST_ROLE}"))

    # 3. Replace app.current_tenant_id() with a SECURITY DEFINER verifier.
    #    Business-table policies reference this function by name and are
    #    secured automatically. Locked search_path + schema-qualified calls
    #    prevent shadowing by runtime-created objects.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.current_tenant_id()
        RETURNS uuid
        LANGUAGE plpgsql
        SECURITY DEFINER
        STABLE
        SET search_path = pg_catalog, public, app
        AS $fn$
        DECLARE
            tid text := current_setting('app.tenant_id', true);
            tok text := current_setting('app.tenant_token', true);
            expected text;
        BEGIN
            IF tid IS NULL OR tid = '' OR tok IS NULL OR tok = '' THEN
                RETURN NULL;
            END IF;
            SELECT encode(
                public.hmac(convert_to(tid, 'UTF8'), secret, 'sha256'), 'hex'
            ) INTO expected
            FROM app.tenant_auth_secret WHERE id = 1;
            IF expected IS NULL OR tok <> expected THEN
                RETURN NULL;
            END IF;
            -- Token matched a value minted by the application; tenant ids are
            -- valid UUIDs. Guard against a malformed value before casting.
            IF tid !~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN
                RETURN NULL;
            END IF;
            RETURN tid::uuid;
        END; $fn$;
        """
    )
    # SECURITY DEFINER should be owned by the migration/admin role, not runtime.
    op.execute("ALTER FUNCTION app.current_tenant_id() OWNER TO postgres;")
    op.execute("REVOKE ALL ON FUNCTION app.current_tenant_id() FROM PUBLIC;")
    op.execute(f"GRANT EXECUTE ON FUNCTION app.current_tenant_id() TO {RUNTIME_ROLE};")
    op.execute(_test_role_sql(f"GRANT EXECUTE ON FUNCTION app.current_tenant_id() TO {TEST_ROLE}"))

    # 4. Ensure checkpoint tables exist. LangGraph normally creates them via
    #    AsyncPostgresSaver.setup() at app startup, but applying RLS in a
    #    migration requires them to exist now. CREATE IF NOT EXISTS is exactly
    #    what the saver itself uses, so this is schema-compatible.
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS checkpoints (
            thread_id text NOT NULL,
            checkpoint_ns text DEFAULT ''::text NOT NULL,
            checkpoint_id text NOT NULL,
            parent_checkpoint_id text,
            type text,
            checkpoint jsonb NOT NULL,
            metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
            PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS checkpoint_writes (
            thread_id text NOT NULL,
            checkpoint_ns text DEFAULT ''::text NOT NULL,
            checkpoint_id text NOT NULL,
            task_id text NOT NULL,
            idx integer NOT NULL,
            channel text NOT NULL,
            type text,
            blob bytea NOT NULL,
            task_path text DEFAULT ''::text NOT NULL,
            PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS checkpoint_blobs (
            thread_id text NOT NULL,
            checkpoint_ns text DEFAULT ''::text NOT NULL,
            channel text NOT NULL,
            version text NOT NULL,
            type text NOT NULL,
            blob bytea,
            PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
        )
        """
    )
    op.execute("CREATE TABLE IF NOT EXISTS checkpoint_migrations (v integer PRIMARY KEY)")
    op.execute("CREATE INDEX IF NOT EXISTS checkpoints_thread_id_idx ON checkpoints (thread_id)")
    op.execute("CREATE INDEX IF NOT EXISTS checkpoint_writes_thread_id_idx ON checkpoint_writes (thread_id)")
    op.execute("CREATE INDEX IF NOT EXISTS checkpoint_blobs_thread_id_idx ON checkpoint_blobs (thread_id)")

    # 5. Migrate checkpoint policies from raw current_setting to the verifier.
    for table in CHECKPOINT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table};")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{table} ON {table}
            FOR ALL
            USING (thread_id LIKE ('agent-' || app.current_tenant_id()::text || '-%'))
            WITH CHECK (thread_id LIKE ('agent-' || app.current_tenant_id()::text || '-%'));
            """
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {RUNTIME_ROLE};")
        op.execute(
            _test_role_sql(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {TEST_ROLE}")
        )


def downgrade() -> None:
    if not _is_postgresql():
        return

    op.execute(_require_runtime_role_sql())

    # Restore raw-GUC checkpoint policies (legacy — only for rollback).
    for table in CHECKPOINT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table};")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{table} ON {table}
            FOR ALL
            USING (thread_id LIKE ('agent-' || current_setting('app.current_tenant_id', true) || '-%'))
            WITH CHECK (thread_id LIKE ('agent-' || current_setting('app.current_tenant_id', true) || '-%'));
            """
        )

    # Restore the legacy invoker function.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.current_tenant_id()
        RETURNS uuid
        LANGUAGE sql
        STABLE
        AS $$
            SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid;
        $$;
        """
    )
    op.execute("ALTER FUNCTION app.current_tenant_id() OWNER TO postgres;")
    op.execute("GRANT EXECUTE ON FUNCTION app.current_tenant_id() TO PUBLIC;")

    op.execute(f"REVOKE ALL ON app.tenant_auth_secret FROM {RUNTIME_ROLE};")
    op.execute(_test_role_sql(f"REVOKE ALL ON app.tenant_auth_secret FROM {TEST_ROLE}"))
    op.execute("DROP TABLE IF EXISTS app.tenant_auth_secret;")

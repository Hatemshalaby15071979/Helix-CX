#!/usr/bin/env bash
# Preflight checks for the production database before running Alembic.
#
# Usage:
#   DATABASE_URL=postgresql+asyncpg://... scripts/preflight_db.sh
#   scripts/preflight_db.sh "postgresql://migrator@host:5432/db"
#
# Checks connectivity, the helix_runtime role (and its safety attributes), the
# optional test-only role, and pgvector/pgcrypto availability. Exits non-zero
# with a readable message on any failure.
set -euo pipefail

DB_URL="${DATABASE_URL:-}"
REQUIRE_PGVECTOR="${REQUIRE_PGVECTOR:-1}"

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
fi
if [[ -n "${1:-}" ]]; then
    DB_URL="$1"
fi

if [[ -z "$DB_URL" ]]; then
    echo "preflight: DATABASE_URL is not set (or pass the DSN as the first argument)" >&2
    exit 2
fi

# psql does not understand the SQLAlchemy driver suffix.
DB_URL="${DB_URL/postgresql+asyncpg:\/\//postgresql:\/\/}"
DB_URL="${DB_URL/postgresql+psycopg:\/\//postgresql:\/\/}"

HERE="$(cd "$(dirname "$0")" && pwd)"
BACKEND_PY="${PREFLIGHT_PYTHON:-$HERE/../backend/.venv/bin/python}"

fail=0
err() {
    printf 'ERROR: %s\n' "$*" >&2
    fail=1
}
if command -v psql >/dev/null 2>&1; then
    q() {
        psql "$DB_URL" -v ON_ERROR_STOP=1 -tAc "$1"
    }
else
    # Operator hosts without the psql client can still run preflight using the
    # backend venv's psycopg. Same read-only queries, no secret is printed.
    q() {
        "$BACKEND_PY" - "$DB_URL" "$1" <<'PY'
import sys
import psycopg

dsn = sys.argv[1].replace("postgresql+asyncpg://", "postgresql://").replace(
    "postgresql+psycopg://", "postgresql://"
)
with psycopg.connect(dsn, autocommit=True) as conn:
    for row in conn.execute(sys.argv[2]).fetchall():
        print("\t".join("" if value is None else str(value) for value in row))
PY
    }
fi

echo "preflight: connectivity"
if ! q "SELECT 1" >/dev/null 2>&1; then
    echo "ERROR: cannot connect to the database at the configured DSN" >&2
    exit 1
fi
echo "  OK"

echo "preflight: roles"
if [[ "$(q "SELECT 1 FROM pg_roles WHERE rolname='helix_runtime'")" == "1" ]]; then
    attrs="$(q "SELECT rolsuper::text||','||rolbypassrls::text||','||rolcanlogin::text FROM pg_roles WHERE rolname='helix_runtime'")"
    echo "  helix_runtime: present (rolsuper,rolbypassrls,rolcanlogin=$attrs)"
    if [[ "$attrs" != "false,false,"* ]]; then
        err "helix_runtime must be NOSUPERUSER and NOBYPASSRLS"
    fi
    if [[ "$attrs" != *",true" ]]; then
        echo "  WARNING: helix_runtime cannot LOGIN; production needs a LOGIN runtime role"
    fi
else
    err "required role 'helix_runtime' is missing; create it before migrating (docs/DEPLOYMENT.md, 'Production migrations')"
fi
if [[ "$(q "SELECT 1 FROM pg_roles WHERE rolname='helix_runtime_test'")" == "1" ]]; then
    echo "  helix_runtime_test: present (test-only; grants applied)"
else
    echo "  helix_runtime_test: absent (optional; test-only grants skipped)"
fi

echo "preflight: extensions"
if [[ "$(q "SELECT 1 FROM pg_extension WHERE extname='vector'")" == "1" ]]; then
    echo "  vector: installed"
elif [[ "$(q "SELECT 1 FROM pg_available_extensions WHERE name='vector'")" == "1" ]]; then
    echo "  vector: available (migrations will create it)"
elif [[ "$REQUIRE_PGVECTOR" == "1" ]]; then
    err "pgvector is not available on this server; install the vector extension"
else
    echo "  vector: not available (REQUIRE_PGVECTOR=0)"
fi
if [[ "$(q "SELECT 1 FROM pg_extension WHERE extname='pgcrypto'")" == "1" ]]; then
    echo "  pgcrypto: installed"
elif [[ "$(q "SELECT 1 FROM pg_available_extensions WHERE name='pgcrypto'")" == "1" ]]; then
    echo "  pgcrypto: available (migrations will create it)"
else
    err "pgcrypto is not available; the tenant-HMAC migration requires it"
fi

echo "preflight: tenant HMAC secret (G15)"
DEV_HEX="$(python3 -c 'import hashlib;print(hashlib.sha256(b"helix-cx-dev-tenant-context-key").hexdigest())')"
SECRET_HEX="${TENANT_CONTEXT_HMAC_SECRET:-}"
lower_secret="$(printf '%s' "$SECRET_HEX" | tr '[:upper:]' '[:lower:]')"
if [[ -n "${ENVIRONMENT:-}" && "${ENVIRONMENT,,}" == "production" && -z "$SECRET_HEX" ]]; then
    err "TENANT_CONTEXT_HMAC_SECRET must be set in production (openssl rand -hex 32)"
fi
if [[ "$lower_secret" == "$DEV_HEX" ]]; then
    err "TENANT_CONTEXT_HMAC_SECRET is the public development key; generate a fresh one (openssl rand -hex 32)"
fi
if [[ -n "$lower_secret" && ! "$lower_secret" =~ ^[0-9a-f]{64,}$ ]]; then
    err "TENANT_CONTEXT_HMAC_SECRET must be at least 64 hex characters (openssl rand -hex 32)"
fi
if [[ "$(q "SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='app' AND c.relname='tenant_auth_secret' AND c.relkind='r'")" == "1" ]]; then
    stored="$(q "SELECT encode(secret,'hex') FROM app.tenant_auth_secret WHERE id=1" || true)"
    if [[ -n "$stored" && "${stored,,}" == "$DEV_HEX" ]]; then
        err "app.tenant_auth_secret stores the public development key; rotate it with scripts/rotate_tenant_secret.sh"
    fi
    if [[ -n "$stored" && -n "$lower_secret" && "${stored,,}" != "$lower_secret" ]]; then
        err "stored tenant HMAC secret does not match TENANT_CONTEXT_HMAC_SECRET; rotate before migrating"
    fi
    echo "  stored tenant HMAC secret: checked"
else
    echo "  stored tenant HMAC secret: table not present yet (pre-migration)"
fi

if [[ "$fail" -ne 0 ]]; then
    echo "preflight: FAILED" >&2
    exit 1
fi
echo "preflight: OK"

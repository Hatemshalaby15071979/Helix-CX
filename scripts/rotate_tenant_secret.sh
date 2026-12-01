#!/usr/bin/env bash
# Rotate the tenant HMAC secret stored in app.tenant_auth_secret (G15).
#
# Usage:
#   DATABASE_URL=postgresql+asyncpg://migrator:...@host:5432/db \
#   TENANT_CONTEXT_HMAC_SECRET="$(openssl rand -hex 32)" \
#   scripts/rotate_tenant_secret.sh
#
# Refuses placeholders and the public development key. Never prints the secret.
# Consequence: all app.tenant_token values minted under the old key stop
# verifying; clients must re-establish sessions so tokens are re-minted.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$HERE/../backend"
PY="$BACKEND/.venv/bin/python"
if [[ ! -x "$PY" ]]; then
    PY="$(command -v python3)"
fi
cd "$BACKEND"
exec "$PY" scripts/rotate_tenant_secret.py "$@"

#!/usr/bin/env bash
# Development environment preflight (F9).
#
# Fails clearly, and early, when the local toolchain has drifted from the
# single supported bootstrap:
#
#   cd backend
#   uv sync --frozen --extra dev --python 3.11
#
# Checks, in order:
#   1. uv is installed;
#   2. backend/.venv exists and is Python 3.11 (not 3.12/3.13/3.14);
#   3. uv.lock is in sync with pyproject.toml (`uv lock --check`);
#   4. the venv can import app.main and pytest (runtime + dev deps present).
#
# It touches no network services and no database, so it is safe to run first.
# Exit codes: 0 ready, 1 drift detected, 2 usage error.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$ROOT/backend"
EXPECTED="3.11"
SYNC_CMD="cd backend && uv sync --frozen --extra dev --python ${EXPECTED}"

fail() {
    printf 'dev_check: ERROR: %s\n' "$*" >&2
    printf 'dev_check: fix with: %s\n' "$SYNC_CMD" >&2
    exit 1
}
info() { printf 'dev_check: %s\n' "$*"; }

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
fi

# 1. uv present.
if ! command -v uv >/dev/null 2>&1; then
    fail "uv is not installed. Install it from https://docs.astral.sh/uv/ and rerun"
fi
info "uv $(uv --version 2>/dev/null | awk '{print $2}') found"

# 2. Project venv exists and is the expected Python minor version.
PY="$BACKEND/.venv/bin/python"
if [[ ! -x "$PY" ]]; then
    fail "no virtualenv at backend/.venv"
fi
VER="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
if [[ "$VER" != "$EXPECTED" ]]; then
    fail "backend/.venv is Python ${VER}, expected ${EXPECTED} (delete backend/.venv and resync)"
fi
info "python ${VER} at backend/.venv"

# 3. Lockfile is in sync with pyproject.toml.
if ! ( cd "$BACKEND" && uv lock --check >/dev/null 2>&1 ); then
    fail "backend/uv.lock is out of sync with pyproject.toml (run: cd backend && uv lock)"
fi
info "uv.lock in sync"

# 4. The venv actually has the runtime and dev dependencies.
if ! ( cd "$BACKEND" && "$PY" -c 'import app.main' >/dev/null 2>&1 ); then
    fail "backend/.venv cannot import app.main (runtime dependencies missing or stale)"
fi
if ! ( cd "$BACKEND" && "$PY" -c 'import pytest' >/dev/null 2>&1 ); then
    fail "backend/.venv is missing pytest (the dev extra is not installed)"
fi
info "runtime and dev dependencies present"

info "OK: environment ready. Run tests with: cd backend && uv run --frozen pytest -q"

#!/usr/bin/env bash
# Agent preflight for Helix-CX. Run this first in every session.
#
#   bash scripts/agent_preflight.sh
#
# It refuses to continue on a dirty tree (so one agent never commits another
# agent's work), rebases main on origin, checks the Python toolchain when the
# backend venv is present, and prints the AGENTS.md sign-in reminder.
#
# Exit codes: 0 ready, 1 not ready, 2 usage error.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
fi

info() { printf 'agent_preflight: %s\n' "$*"; }
fail() { printf 'agent_preflight: ERROR: %s\n' "$*" >&2; exit 1; }

info "repo: $ROOT"
info "HEAD: $(git rev-parse --short HEAD)  branch: $(git rev-parse --abbrev-ref HEAD)"

if [[ -n "$(git status --porcelain)" ]]; then
    git status --short
    fail "working tree is dirty. Commit or stash your own work before starting; never commit another agent's work."
fi

git fetch origin --quiet
if [[ "$(git rev-parse --abbrev-ref HEAD)" == "main" ]]; then
    info "rebasing main on origin/main"
    git pull --rebase --autostash origin main
else
    info "not on main; leaving the branch as-is. Rebase onto origin/main yourself before opening a PR."
fi

if [[ -x backend/.venv/bin/python ]]; then
    info "checking the backend toolchain"
    bash scripts/dev_check.sh
else
    info "no backend/.venv; skipping dev_check (docs-only agents are fine, code agents must bootstrap: cd backend && uv sync --frozen --extra dev --python 3.11)"
fi

cat <<'EOF'

agent_preflight: ready.
Before you touch a file:
  1. Read AGENTS.md §1 (status) and §4 (claim table).
  2. Claim one stage and add a sign-in entry with the UTC time, agent/client,
     scope, baseline HEAD, branch, files owned, and do-not-touch list.
  3. Follow PLAN.md only.
Before you stop:
  4. Append evidence to docs/closure/evidence.md.
  5. Sign out in AGENTS.md §5 (result, commits, CI run, evidence, next).
  6. Push and wait for CI on the exact commit.

Sign-in template:

### YYYY-MM-DDTHH:MM:SSZ — <stage> — <agent> (<model/client>)
- **Agent / client:**
- **Sign-in (UTC):**
- **Scope:**
- **Baseline HEAD:**
- **Branch:**
- **Files owned:**
- **Do NOT touch:**
- **Dependencies / blocked by:**
- **Sign-out (UTC):**
- **Result:** COMPLETE / PARTIAL / BLOCKED
- **Commits:**
- **CI run:**
- **Evidence:**
- **Next:**
EOF

#!/usr/bin/env bash
# Restore a custom-format PostgreSQL dump to an isolated target for E4 rehearsal.
# The target is never dropped by this script. The operator owns cleanup.
set -euo pipefail

usage() {
  cat >&2 <<'USAGE'
Usage: RESTORE_TARGET_ISOLATED=YES PGSERVICE=restore_target \
  scripts/restore_rehearsal.sh <backup.dump> <expected-alembic-revision>

Uses a pg_service.conf entry named `restore_target`, injected by the secret
manager with mode 0600. Run only against a new, isolated, disposable database.
USAGE
}

if [[ $# -ne 2 || "${RESTORE_TARGET_ISOLATED:-}" != "YES" || "${PGSERVICE:-}" != "restore_target" ]]; then
  usage
  exit 2
fi
backup=$1
expected_revision=$2
if [[ ! -f "$backup" || ! -r "$backup" ]]; then
  echo "ERROR: backup file is missing or unreadable" >&2
  exit 2
fi
if [[ ! "$expected_revision" =~ ^[0-9a-f]{12}$ ]]; then
  echo "ERROR: expected Alembic revision must be 12 lowercase hex characters" >&2
  exit 2
fi
for tool in pg_restore psql; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "ERROR: required tool not found: $tool" >&2
    exit 2
  fi
done

start=$(date -u +%Y-%m-%dT%H:%M:%SZ)
printf 'restore_start_utc=%s\n' "$start"
printf 'restore_target_isolated=YES\n'
pg_restore --no-owner --clean --if-exists --exit-on-error \
  --dbname=service=restore_target "$backup"
printf 'restore_finished_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"

actual_revision=$(psql service=restore_target -XAtqc 'SELECT version_num FROM alembic_version')
if [[ "$actual_revision" != "$expected_revision" ]]; then
  printf 'ERROR: migration_revision=%s expected=%s\n' "$actual_revision" "$expected_revision" >&2
  exit 1
fi
printf 'migration_revision=%s\n' "$actual_revision"
constraint_errors=$(psql service=restore_target -XAtqc \
  "SELECT count(*) FROM pg_constraint WHERE NOT convalidated")
if [[ "$constraint_errors" != 0 ]]; then
  printf 'ERROR: unvalidated_constraints=%s\n' "$constraint_errors" >&2
  exit 1
fi
printf 'unvalidated_constraints=%s\n' "$constraint_errors"
psql service=restore_target -XAtqc \
  "SELECT tablename || ':rls=' || rowsecurity FROM pg_tables WHERE schemaname='public' AND tablename IN ('users','conversations','messages','audit_events','resume_dispatches','voice_sessions','voice_audio_artifacts','retention_run_tenants') ORDER BY tablename"
rls_table_count=$(psql service=restore_target -XAtqc \
  "SELECT count(*) FROM pg_tables WHERE schemaname='public' AND rowsecurity AND tablename IN ('users','conversations','messages','audit_events','resume_dispatches','voice_sessions','voice_audio_artifacts','retention_run_tenants')")
if [[ "$rls_table_count" != 8 ]]; then
  printf 'ERROR: protected_tables_with_RLS=%s expected=8\n' "$rls_table_count" >&2
  exit 1
fi
printf 'protected_tables_with_RLS=%s\n' "$rls_table_count"
runtime_role_ok=$(psql service=restore_target -XAtqc \
  "SELECT count(*) FROM pg_roles WHERE rolname='helix_runtime' AND NOT rolsuper AND NOT rolbypassrls")
if [[ "$runtime_role_ok" != 1 ]]; then
  printf 'ERROR: helix_runtime least-privilege role check failed\n' >&2
  exit 1
fi
printf 'helix_runtime=NOSUPERUSER,NOBYPASSRLS\n'
printf 'NEXT: verify required RLS policies, app readiness, and a cross-tenant denial test before owner acceptance.\n'

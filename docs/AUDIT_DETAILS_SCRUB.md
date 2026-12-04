# Audit-details scrub (pre-G18 remediation)

Status: **operator runbook, dry-run by default.** This repository never runs the
real scrub against a real database. G18 redacts content-bearing keys on *new*
writes; this command remediates *historical* `audit_events.details` rows that may
predate that redaction.

## What it does

`app.services.retention.scrub_audit_details` walks `audit_events` per tenant under
the tenant RLS context and replaces every detail key that is not on the allowlist
with the fixed marker `[REDACTED]`. It never deletes rows.

Allowlist (kept): identifiers, counts, status values and window values. Everything
else — tool arguments, transcript excerpts, before/after state, raw errors — is
replaced.

## Safety gates

| Gate | Behaviour |
|---|---|
| Dry run | Default. `--dry-run` (or no flag) scans and reports, changes nothing. |
| `AUDIT_DETAILS_SCRUB_ENABLED` | Must be `true` for the real (`--scrub-audit-details`) mode; otherwise the command raises. |
| `LEGAL_HOLD` | When `true`, the real mode raises and refuses. |
| Tenant context | Every tenant batch is preceded by `_tenant_scoped`, which sets and verifies `app.current_tenant_id()`. |
| Backup | **Take a verified backup before any real run.** The dry run is safe; the apply is not reversible. |

## Usage

Dry run (always safe):

```
cd backend
python -m app.services.retention --dry-run
```

Real run (only after a verified backup, with the flag enabled):

```
AUDIT_DETAILS_SCRUB_ENABLED=true python -m app.services.retention --scrub-audit-details
```

If both flags are present, the dry run wins.

## Output

A single JSON line is printed:

```json
{"mode": "dry-run", "rows_scanned": N, "rows_needing_change": M, "rows_changed": 0, "redacted_keys": {"<key>": count}}
```

- `rows_scanned` — total audit rows inspected.
- `rows_needing_change` — rows whose details contain a non-allowlisted key.
- `rows_changed` — always `0` in dry run; equals `rows_needing_change` in apply.
- `redacted_keys` — per-key count of redactions, for review before applying.

## What this is not

- It is not the independent security assessment.
- It does not decide the G18 audit retention horizon (owner-owned).
- It does not touch operator log retention (G19, owner-owned).

# Retention schedule (matches the code)

> **Self-prepared, not legal advice, not reviewed by a lawyer.**
> The periods below are the **defaults in the code on 2026-12-05**. Whether they
> satisfy any particular law is `UNVERIFIED` (`SOURCES.md`).

## Enforced automatically

| Data | Table / store | Setting | Default | What happens at expiry | Enforced by |
|---|---|---|---|---|---|
| Voice transcript | `messages` (voice channel), agent checkpoints | `VOICE_TRANSCRIPT_RETENTION_DAYS` | 30 | Rows deleted; checkpoints purged with the conversation | `backend/app/services/retention.py` |
| Voice audio | `voice_audio_artifacts` + files | `VOICE_TRANSCRIPT_RETENTION_DAYS` | 30 | File unlinked, row marked deleting | same |
| Chat messages and conversations | `messages`, `conversations` | `CHAT_RETENTION_DAYS` | 90 | Rows deleted | same |
| Approval content | `approvals` | `APPROVAL_CONTENT_RETENTION_DAYS` | 90 | Content blanked to `[REDACTED]`, JSON set to `{}`, `scrubbed_at` set; row kept | same |
| Tool interaction content | `interactions` | `INTERACTION_CONTENT_RETENTION_DAYS` | 90 | Content blanked, `scrubbed_at` set; row kept | same |
| Queued dispatch records | `resume_dispatches` | `OUTBOX_RETENTION_DAYS` | 30 | Rows deleted | same |

Hard limits:

* Every day setting is capped at `MAX_RETENTION_DAYS = 365`.
* `VOICE_TRANSCRIPT_RETENTION_DAYS = 0` disables the purge and, in production,
  requires a non-empty `RETENTION_WAIVER_REASON`.
* `LEGAL_HOLD=true` refuses **all** deletes and content scrubs and writes a
  `held` run row.

## Not automatic — operator policy

| Data | Setting / document | Provisional period | Status |
|---|---|---|---|
| Audit events | `docs/AUDIT_DETAILS_SCRUB.md`; `AUDIT_DETAILS_SCRUB_ENABLED` | 365 days online, then archive; never auto-deleted | Provisional (R10-C), owner confirmation pending |
| Application logs | operator log pipeline | 30 days, redacted, named operators only | Provisional (R10-C), owner confirmation pending |
| Account data | account lifecycle | Until the account is closed | Not a retention job |
| Consent records | `consent_records` | Life of the record | Kept for accountability |
| DSR ledger | `dsr_requests` | Life of the ledger | Kept for accountability |

## Deliberately not deleted

Rows are kept, with content blanked, for approvals, interactions and audit
events. Deleting them would erase the evidence that a human approved an action
and that the action happened. The privacy notice tells subjects this.

## How to verify

```bash
cd backend
python -m app.services.retention            # one run, prints a JSON report
python -m app.services.retention --dry-run  # audit-details scrub preview
pytest tests/test_retention.py -q
```

The worker writes a `retention_runs` row per run and a heartbeat file when
`RETENTION_HEARTBEAT_FILE` is set. A `partial` run exits non-zero.

## Owner decisions still open

1. Confirm the 365-day audit horizon (G18) and the 30-day log policy (G19).
2. Confirm the per-category day values for Egypt and the Gulf after local legal
   advice. The current numbers are engineering defaults, not legal advice.

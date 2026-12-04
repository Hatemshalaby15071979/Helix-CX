# Transcript inventory (R1-F / G7 + R1-E)

Every location where **transcript or conversation content** is stored, whether
**retention purges it**, and the test proving it. Anything not covered is a
numbered new gap (G16+) with a recommendation. Nothing is left unstated.

Authoritative purge: `app/services/retention.py` (`python -m app.services.retention
[--loop]`), per-tenant `app.retention_tenant_ids()`, `app.tenant_context`,
`app.current_tenant_id()`, RLS. Voice retention window
`VOICE_TRANSCRIPT_RETENTION_DAYS` (>=1 or 0+`RETENTION_WAIVER_REASON`). The
non-voice chat window `CHAT_RETENTION_DAYS` (default 90, 1..365, production
guardrail) is consumed by the chat purge (G16): non-voice messages and fully
expired non-voice conversations are deleted under the same lock/RLS/cutoff.

## Voice tables

R4 re-check: the tables below were matched against current `backend/app/models/`,
`backend/app/services/retention.py`, and the CI tests. The G16 conversation
protection case covers both a PENDING approval and non-terminal outbox rows
(PENDING and CLAIMED); it asserts the old conversation and message remain.

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| `public.voice_sessions` (`status`, `conversation_id`, `language`, `current_turn`, …; no raw text) | Session metadata, not transcript text | **Yes** — `delete(VoiceSession)` when `completed_at < cutoff` | `tests/test_retention.py::test_purge…` (13+; `test_zero_days…`; `test_tenant_a_cannot_delete_tenant_b_rows`); `test_rls_integration.py` voice tables |
| `public.voice_connection_tickets` (short-lived WS tickets) | No conversation content (token hash, expiry) | **Not retention-purged** (ticket TTL `VOICE_TICKET_TTL_SECONDS`, expiry checked at redeem; `consume_ticket`) | `tests/test_voice_security.py`; `test_voice_api.py::test_websocket_unauthenticated_rejected`; **G16 note** (see below) |
| `public.messages` (voice-originated conversation messages; `conversation_id` → voice session) | **Yes** (message `content`) | **Yes** — `_delete_voice_messages` deletes `Message` rows for old voice conversations under tenant RLS, `batch_size`, `cutoff` | `tests/test_retention.py::test_messages…`; `test_retention.py::test_tenant_a_cannot_delete_tenant_b_rows`; `test_rls_integration.py::test_tenant_isolation…messages` |
| `public.voice_audio_artifacts` (`storage_path`, `state`, `sha256`, sizes; audio files on disk when `VOICE_STORE_AUDIO`) | Audio recordings when persistence on; metadata always | **Yes** — `_eligible_artifacts` + `delete(VoiceAudioArtifact)`, file removed under abs `voice_audio_root()`, unlink failure audited + retryable; RLS; off by default | `tests/test_retention.py::test_unlink_failure…`; `test_voice_security`; `test_production_template_boot::test_audio_persistence_off_by_default_and_guarded`; R1-C |
| `public.retention_runs`, `public.retention_run_tenants` (run records; no transcript content) | No | Run records kept (audit); `retention_run_tenants` per-tenant, RLS | `tests/test_retention.py`; `test_rls_integration.py::…retention_run_tenants` (R1-E); `app.retention_tenant_ids()` |

## Chat / conversation tables

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| `public.conversations` (`title`, `language`, `channel`, …) | Conversation metadata; title may echo content | **Yes (G16)** — non-voice conversations with no message newer than `CHAT_RETENTION_DAYS`, no voice session/ticket, and no open approval/non-terminal outbox row are deleted; referencing audit/approval/support/interaction rows keep their row and lose only `conversation_id` | `tests/test_retention.py::test_chat_purges_old_keeps_recent`; `…open_approval_and_pending_outbox_protect_conversation`; `…second_run_is_noop`; `…tenant_a_cannot_delete_tenant_b_rows` |
| `public.messages` (all chat messages, not only voice) | **Yes** | **Yes (G16)** — non-voice messages with `is_transcribed=false` older than `CHAT_RETENTION_DAYS`, batch, under tenant RLS; voice messages remain covered by the voice purge | `tests/test_retention.py::test_chat_purges_old_keeps_recent`; `…tenant_a_cannot_delete_tenant_b_rows`; `test_rls_integration.py` RLS on `messages` |

## LangGraph checkpoint tables (agent memory)

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| `public.checkpoints` (`thread_id`, `checkpoint`, `metadata`) | **Yes** — agent state may contain transcript/conversation snapshots | **Yes** — `DELETE FROM checkpoints WHERE thread_id IN (voice threads)`, thread ids `agent-{tenant}-{conversation}-t{n}`; **RLS `tenant_isolation_checkpoints` on `thread_id ~ 'agent-' || current_tenant_id() || '-%'`** | `app/services/retention.py` `CHECKPOINT_TABLES`; `tests/test_retention.py` (checkpoint purge via `checkpoints_deleted`); `test_rls_integration.py` (RLS on `checkpoints*`); `tests/test_phase10_rls.py`. (RLS policy `tenant_isolation_checkpoints` verified live.) |
| `public.checkpoint_writes` (`thread_id`, writes) | Possibly (pending writes) | **Yes** (same thread ids); RLS | `tests/test_retention.py`; `app/services/retention.py` |
| `public.checkpoint_blobs` (`thread_id`, blobs) | Possibly (stored blobs) | **Yes** (same thread ids); RLS | `tests/test_retention.py`; `app/services/retention.py` |
| `public.checkpoint_migrations` (langgraph schema version) | No conversation content | n/a (version table; no RLS) | langgraph-checkpoint-postgres; **G16-not-needed** |
| `app.retention_tenant_ids()` | No (returns tenant ids only) | n/a | `test_rls_integration.py::TestRetentionTenantIdsSecurity` (R1-A) |

## Resume / outbox / approval-linked content

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| `public.resume_dispatches` (outbox; `approval_id`, `conversation_id`, `tenant_id`, `turn_index`, `execution_thread`, `idempotency_key`, `status`, `attempts`, `worker_id`, `lease_expires_at`, `last_error_code`, `completed_at`) | **No payload stored.** Identifiers and scheduling/lease state only; no transcript or tool-argument content columns. A schema assertion checks payload/message/content/transcript/tool-argument columns are absent. | **Yes (G17, R3).** `COMPLETED`/`FAILED`/`CANCELLED` rows older than `OUTBOX_RETENTION_DAYS` (default 30) purged in batches under explicit `tenant_id` predicate **and** per-tenant RLS; recent terminal rows and all non-terminal rows kept. Non-terminal rows protect their conversation from G16 chat purge. Redaction N/A (no payload column). | `tests/test_outbox_retention.py::test_resume_dispatch_has_no_content_payload_columns`; `test_purge_completed_dispatches`; `…failed_dispatches`; `…cancelled_dispatches`; `…purge_skips_non_terminal`; `…purge_respects_tenant_isolation`; `…purge_batch_processing`; `…run_retention_includes_outbox`; `tests/test_retention.py::test_outbox_tenant_a_cannot_delete_tenant_b_rows`; **G17** |
| `public.approvals` (`action_description`, `action_details`, `tool_name`, `tool_parameters`, `before_state`, `after_state`, `approver_notes`, IDs/status/timestamps) | **Yes, can contain content/tool arguments/state.** `action_details`/`tool_parameters`/`before_state`/`after_state` are JSON payloads; `action_description`/`approver_notes` are text. | **Scrubbed (G22, R9-C).** After `APPROVAL_CONTENT_RETENTION_DAYS` (default 90) a settled approval's content columns are replaced with `[REDACTED]`/NULL and `scrubbed_at` is set; the row, ids, tenant, status, tool_name, timestamps and audit references are kept. Never scrubbed while the approval is `PENDING` or its conversation is protected by a `PENDING`/`CLAIMED` outbox row. `LEGAL_HOLD` blocks it. Idempotent second run. | Schema/model: `backend/app/models/approval.py`. Scrub: `backend/app/services/retention.py::_scrub_content_tenant`. Proving tests: `tests/test_g22_content_scrub.py` (old scrubbed, recent kept, open kept, outbox-protected kept, tenant isolation, second-run no-op, legal hold, no original text remains). **G22 CLOSED (engineering, R9-C).** |
| `public.interactions` (`tool_name`, `tool_description`, `tool_parameters`, `result`, `error_message`, escalation fields, IDs/status/timestamps) | **Yes, can contain tool arguments/results/errors.** `tool_parameters`/`result` are JSON; `error_message`/descriptions are text. | **Scrubbed (G22, R9-C).** After `INTERACTION_CONTENT_RETENTION_DAYS` (default 90) a terminal interaction's `tool_parameters`, `result` and `error_message` are replaced with NULL/`[REDACTED]` and `scrubbed_at` is set; ids, tenant, status, tool_name, timestamps and audit references are kept. Never scrubbed while `PENDING`/`IN_PROGRESS` or while linked to a pending approval / protected conversation. `LEGAL_HOLD` blocks it. | Schema/model: `backend/app/models/interaction.py`. Scrub: `backend/app/services/retention.py::_scrub_content_tenant`. Proving tests: `tests/test_g22_content_scrub.py`. **G22 CLOSED (engineering, R9-C).** |
| `public.checkpoint_writes` / `public.checkpoint_blobs` / `public.checkpoints` for **protected** conversations | **Yes.** May contain serialized agent state, transcript fragments, tool args/results. | **Partially (by design).** Purged only when the conversation is eligible for G16/G7 purge. If a conversation is protected by an open approval or non-terminal outbox row, its checkpoints remain until protection clears and a later purge runs — this is intended: a protected conversation must not lose state. | `backend/app/services/retention.py` checkpoint purge path; `tests/test_retention.py` chat purge protections; `tests/test_g22_content_scrub.py::test_g22_checkpoint_protected_until_conversation_purgeable` proves a checkpoint is never purged while the conversation is protected. **G22 CLOSED (engineering, R9-C).** |

## Audit events

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| `public.audit_events` (`event_type`, `details`, …) | `details` previously could carry content fragments (tool arguments, threat excerpts, before/after state, raw errors) | **Never purged.** `record_event` now strips content-bearing keys from `details` (G18). Historical rows may predate that: an opt-in, **dry-run-first** scrub (`scrub_audit_details`, `AUDIT_DETAILS_SCRUB_ENABLED=false` by default) replaces non-allowlisted keys and keeps ids/counts/status/window values; runbook `docs/AUDIT_DETAILS_SCRUB.md`. Retention writes audit rows (counts/window only). Horizon is an owner decision. | `tests/test_audit_redaction.py`; `tests/test_retention.py::test_purge_preserves_audit_events_and_does_not_leak_transcript`; `tests/test_g22_content_scrub.py::test_g22_audit_details_dry_run_changes_nothing` and `…apply_keeps_only_allowlist`; `test_rls_integration.py` RLS on `audit_events`; **G18 (horizon owner-owned)** |

## Logs

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| Application logs (`app.*`, structured redacted) | No raw transcript by design (`scan_untrusted_text`, no `str(e)`, redaction); retention logs `[retention] …`; **no transcript text logged by retention** | n/a (log retention is the operator's log pipeline, not this job) | `tests/test_voice_security.py` no-secret-leak; `app/services/retention.py` logs counts only; `docs/OBSERVABILITY.md`; **G19 note** |
| `app/audit_events` vs logs distinction | Logs are not the DB | n/a | — |

## Numbered gaps

R4 re-check (2026-12-03): G16–G21 were reconciled against the current retention
implementation and R1/R3 evidence. G16–G18 code controls have test evidence; G18
audit horizon and G19 operator log controls remain owner-owned. G20/G21 are fixed
and evidenced in the R3 section of `docs/closure/evidence.md`.

- **G16 — CLOSED (R1-G).** Non-voice `messages` and fully expired non-voice `conversations` are now purged under the same per-tenant RLS, advisory lock, frozen cutoff and batching, using `CHAT_RETENTION_DAYS` (default 90, `ge=1`, `le=365`). Conversations with an open approval or non-terminal outbox row, a recent message, or a voice session/ticket are kept. Audit/approval/support/interaction rows survive with `conversation_id` NULL. Proving tests listed in the chat table above.
- **G17 — CLOSED (R3), wording corrected 2026-12-04.** `public.resume_dispatches` (outbox) stores **no payload** (identifiers + scheduling/lease state only). There is **no approval/tool-argument content in the outbox table**; any such content is stored elsewhere (see G22). Retention purges terminal outbox rows by `OUTBOX_RETENTION_DAYS`; non-terminal rows protect conversations from G16. Defense-in-depth explicit `tenant_id` predicate is required (R3).
- **G18 — CLOSED for redaction (R1-G); horizon owner-owned.** `record_event` strips content-bearing keys from `audit_events.details` at any depth. Audit is never purged. **OWNER DECISION:** audit retention horizon/legal hold is owner-owned.
- **G19 — owner-owned, R6/E3.** Operator log retention/redaction/access control are R6/E3 runbook requirements. No transcript logged by the application.
- **G20 — CLOSED (R3).** Outbox purge lacked tenant context under RLS; fixed with per-batch context.
- **G21 — CLOSED (R3).** Outbox purge lacked explicit tenant predicate; fixed and proven load-bearing.
- **G22 — CLOSED (engineering, R9-C, 2026-12-04). Approval/interaction content scrub.** `public.approvals` content columns (`action_description`, `action_details`, `tool_parameters`, `before_state`, `after_state`, `approver_notes`) and `public.interactions` content columns (`tool_parameters`, `result`, `error_message`) are **scrubbed, not deleted**, after `APPROVAL_CONTENT_RETENTION_DAYS`/`INTERACTION_CONTENT_RETENTION_DAYS` (default 90, `ge=1`). Rows keep ids, tenant, status, tool_name, timestamps and audit references; `scrubbed_at` marks them and makes a second run a no-op. Rows are never scrubbed while an approval is `PENDING`, an interaction is `PENDING`/`IN_PROGRESS`, or the conversation is protected by a `PENDING`/`CLAIMED` outbox row. Per-tenant RLS context is set and verified before every statement; the global `LEGAL_HOLD` refuses all deletes and scrubs and writes a `held` run row. Checkpoints of protected conversations are retained until the conversation is purgeable (intended). Historical audit `details` can be remediated with the opt-in dry-run-first scrub (`docs/AUDIT_DETAILS_SCRUB.md`). Proving tests: `tests/test_g22_content_scrub.py` (8). Migration `2f3b4c5d6e7a`. **G18 audit horizon and G19 log policy remain owner-owned.**

## Summary

- Voice transcript text lives in `messages` (voice) + `voice_sessions` + agent **checkpoint** tables; purged for eligible voice conversations by retention (plus RLS-scoped checkpoint purge).
- Non-voice chat `messages` and expired `conversations` are purged by G16 when eligible.
- Audio recordings: off by default; when on purged/unlinked on eligible voice rows.
- `voice_connection_tickets` use short TTL (not retention-purged).
- Retention writes run records and count-only audit rows (no transcript).
- **`resume_dispatches` contains no payload/tool-argument content (G17).** Approval and interaction rows may contain tool arguments/state/notes and are **not purged/scrubbed** by current retention (G22). Checkpoints may persist while conversations remain protected by open approvals/non-terminal outbox rows.
- Audit `details` redacted on write (G18); audit never purged; horizon owner-owned. Historical content in old `details` rows is possible unless retroactively scrubbed (owner decision).
- No transcript text logged by retention; operator log retention is owner-owned (G19).
- **G16,G17,G18-redaction,G20,G21,G22 closed (engineering evidence). G18 horizon and G19 remain owner-owned.**

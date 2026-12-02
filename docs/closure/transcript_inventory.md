# Transcript inventory (R1-F / G7 + R1-E)

Every location where **transcript or conversation content** is stored, whether
**retention purges it**, and the test proving it. Anything not covered is a
numbered new gap (G16+) with a recommendation. Nothing is left unstated.

Authoritative purge: `app/services/retention.py` (`python -m app.services.retention
[--loop]`), per-tenant `app.retention_tenant_ids()`, `app.tenant_context`,
`app.current_tenant_id()`, RLS. Retention window `VOICE_TRANSCRIPT_RETENTION_DAYS`
(>=1 or 0+`RETENTION_WAIVER_REASON`).

## Voice tables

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
| `public.conversations` (`title`, `language`, `channel`, …) | Conversation metadata; title may echo content | **Not purged by the voice-retention job** (voice retention targets `voice_sessions` + voice `messages` + voice audio + checkpoints for voice threads) | **G16** (see below) |
| `public.messages` (all chat messages, not only voice) | **Yes** | Only `messages` on old voice conversations are purged, restricted to `channel == 'voice' OR is_transcribed` (`_delete_voice_messages` on `conversation_id`s from `voice_sessions` + `cutoff`, batch, under tenant RLS). **Non-voice chat `messages` are NOT purged.** | **G16** (see below); `test_rls_integration.py` RLS on `messages` |

## LangGraph checkpoint tables (agent memory)

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| `public.checkpoints` (`thread_id`, `checkpoint`, `metadata`) | **Yes** — agent state may contain transcript/conversation snapshots | **Yes** — `DELETE FROM checkpoints WHERE thread_id IN (voice threads)`, thread ids `agent-{tenant}-{conversation}-t{n}`; **RLS `tenant_isolation_checkpoints` on `thread_id ~ 'agent-' || current_tenant_id() || '-%'`** | `app/services/retention.py` `CHECKPOINT_TABLES`; `tests/test_retention.py` (checkpoint purge via `checkpoints_deleted`); `test_rls_integration.py` (RLS on `checkpoints*`); `tests/test_phase10_rls.py`. (RLS policy `tenant_isolation_checkpoints` verified live.) |
| `public.checkpoint_writes` (`thread_id`, writes) | Possibly (pending writes) | **Yes** (same thread ids); RLS | `tests/test_retention.py`; `app/services/retention.py` |
| `public.checkpoint_blobs` (`thread_id`, blobs) | Possibly (stored blobs) | **Yes** (same thread ids); RLS | `tests/test_retention.py`; `app/services/retention.py` |
| `public.checkpoint_migrations` (langgraph schema version) | No conversation content | n/a (version table; no RLS) | langgraph-checkpoint-postgres; **G16-not-needed** |
| `app.retention_tenant_ids()` | No (returns tenant ids only) | n/a | `test_rls_integration.py::TestRetentionTenantIdsSecurity` (R1-A) |

## Resume / outbox

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| `public.resume_dispatch` (outbox; `payload`, `conversation_id`, `tenant_id`, `status`, `claimed_by`, `claimed_at`, …) | **Payloads may contain transcript/conversation content** | **Not purged by voice retention.** Currently also not cleared on terminal status by retention. | `tests/agents/…`; `app/services/resume_dispatcher.py`; **G17** (see below) |

## Audit events

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| `public.audit_events` (`event_type`, `details`, …) | `details` may carry content fragments; retention itself writes audit rows (`RETENTION`/`audio_file_delete_failed`, `audio_file_removed`) | **Not purged.** Retention *adds* audit records; it does not delete audit history. | `tests/test_retention.py::test_unlink_failure_is_audited…`; `test_rls_integration.py` RLS on `audit_events`; **G18** (see below) |

## Logs

| Location | Stores transcript/conversation content? | Purged by retention? | Proving test |
|---|---|---|---|
| Application logs (`app.*`, structured redacted) | No raw transcript by design (`scan_untrusted_text`, no `str(e)`, redaction); retention logs `[retention] …`; **no transcript text logged by retention** | n/a (log retention is the operator's log pipeline, not this job) | `tests/test_voice_security.py` no-secret-leak; `app/services/retention.py` logs counts only; `docs/OBSERVABILITY.md`; **G19 note** |
| `app/audit_events` vs logs distinction | Logs are not the DB | n/a | — |

## Uncovered / new numbered gaps

- **G16 — general chat `messages` and `conversations` are not purged by the voice-retention job.** Only `channel=='voice' OR is_transcribed` messages on old voice conversations are purged. **Recommendation:** extend retention to a separate `CHAT_RETENTION_DAYS` purge of non-voice `messages` + `conversations` under the same per-tenant RLS, or record an explicit owner decision that chat retention is out of scope. **Not silently accepted; not implemented in R1-F (scope).**
- **G17 — `resume_dispatch` outbox payloads are not purged and not cleared on terminal status by retention.** **Recommendation:** on `COMPLETED`, retain only non-content fields (or redact `payload`), and add retention of terminal rows older than a window under tenant RLS; keep the atomic-claim fix from **R3/G10**. **Not implemented in R1-F.**
- **G18 — `audit_events.details` may contain content fragments and is never purged.** **Recommendation:** keep audit (tamper-evidence) but redact content in `details`, or add a separate long-horizon audit-retention policy; do not weaken audit. **Not implemented in R1-F.**
- **G19 — operator log retention is external to the app.** No transcript is logged, but log *retention* depends on the operator's log pipeline. **Recommendation:** document required log retention in R6/E3. **Not a code gap; stated.**

## Summary

- Voice transcript text lives in `messages` (voice) + `voice_sessions` + agent **checkpoint** tables; all voice ones are purged under tenant RLS.
- Audio recordings are **off by default**; when on, stored under absolute `voice_audio_root()`, purged + unlinked, audited.
- `voice_connection_tickets` use short TTL, not retention-purge.
- Retention itself writes audit + retention run records (not transcript).
- No transcript text is logged.
- **G16, G17, G18, G19** recorded above; **not implemented** in R1-F; G10 is **R3**; **nothing is left unstated.**

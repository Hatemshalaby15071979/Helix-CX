# Data protection notes (owner + local counsel)

**Not legal advice.** Every question below is marked **local legal advice
required**. This file maps what the system stores and the settings that control
retention, so a lawyer can advise on Egypt and Gulf obligations without reading
the code.

Target markets: **Egypt** and the **Gulf** (e.g. Saudi Arabia, UAE). Initial
clients: none yet. The system is on-premises; there is no cloud processor by
default.

## Personal-data categories and where they live

| Category | Where stored | Content | Retention control |
|---|---|---|---|
| Voice audio | `public.voice_audio_artifacts` + files on disk (only when `VOICE_STORE_AUDIO=true`) | Recordings of the caller | `VOICE_TRANSCRIPT_RETENTION_DAYS`; off by default |
| Voice transcripts | `public.messages` (voice), agent checkpoints | Caller/agent speech as text | `VOICE_TRANSCRIPT_RETENTION_DAYS`; checkpoints purged when the conversation is purgeable |
| Chat transcripts | `public.messages`, `public.conversations` | Typed conversation | `CHAT_RETENTION_DAYS` |
| Approval content | `public.approvals` | Action description/details, tool parameters, before/after state, approver notes | `APPROVAL_CONTENT_RETENTION_DAYS` (scrubbed, row kept) |
| Tool/interaction content | `public.interactions` | Tool parameters, result, error message | `INTERACTION_CONTENT_RETENTION_DAYS` (scrubbed, row kept) |
| Audit events | `public.audit_events` | Event type + redacted details; historical rows may predate redaction | Never purged; horizon is an **owner decision**; opt-in dry-run scrub in `docs/AUDIT_DETAILS_SCRUB.md` |
| Application logs | Operator log pipeline | Redacted operational logs; no transcript by design | **G19 — owner/operator policy** |
| Account data | `public.users`, `public.tenants` | Names, emails, password hashes (Argon2id) | Account lifecycle, not the retention job |

## Retention settings (defaults)

`VOICE_TRANSCRIPT_RETENTION_DAYS`, `CHAT_RETENTION_DAYS`,
`OUTBOX_RETENTION_DAYS`, `APPROVAL_CONTENT_RETENTION_DAYS` (90),
`INTERACTION_CONTENT_RETENTION_DAYS` (90). A global `LEGAL_HOLD=true` refuses all
deletes and scrubs and writes a `held` run row. See
`docs/closure/transcript_inventory.md` for the authoritative map.

## Cross-border and processors

- Default deployment is on-premises; no cloud speech provider is assumed.
- If a speech or model provider is external, its data region and retention must
  be recorded in `VOICE_DATA_REGION` and `VOICE_PROVIDER_RETENTION_POLICY`, and
  reviewed for cross-border transfer. **local legal advice required.**

## Open questions — each requires local legal advice

1. **Egypt (Personal Data Protection Law):** lawful basis and consent wording for
   recording calls; retention limits; cross-border transfer rules; breach
   notification. **local legal advice required.**
2. **Saudi Arabia (PDPL):** consent and purpose limitation; retention; transfer
   outside the Kingdom; whether recordings are "sensitive". **local legal advice
   required.**
3. **UAE:** which regime applies (federal vs a free-zone regime such as DIFC/ADGM);
   consent, retention and transfer. **local legal advice required.**
4. **Data-subject requests:** how erasure/access interacts with legal hold and
   audit retention. **local legal advice required.**
5. **Voice is biometric-adjacent:** whether call recordings count as sensitive
   data in each market. **local legal advice required.**
6. **Retention horizon (G18) and log policy (G19):** owner must set the numbers;
   counsel must confirm they are lawful. **local legal advice required.**

No legal conclusion is drawn here. This document is an input to that advice.

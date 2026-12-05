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
| Audit events | `public.audit_events` | Event type + redacted details; historical rows may predate redaction | **PROVISIONAL (R10-C): 365 days online, then archive; never deleted automatically.** Opt-in dry-run scrub in `docs/AUDIT_DETAILS_SCRUB.md`. Owner confirmation pending; local legal advice required. |
| Application logs | Operator log pipeline | Redacted operational logs; no transcript by design; redaction on by default | **PROVISIONAL (R10-C): 30 days; access limited to named operators; redaction on by default.** Owner confirmation pending; local legal advice required. |
| Account data | `public.users`, `public.tenants` | Names, emails, password hashes (Argon2id) | Account lifecycle, not the retention job |

## Retention settings (defaults)

`VOICE_TRANSCRIPT_RETENTION_DAYS`, `CHAT_RETENTION_DAYS`,
`OUTBOX_RETENTION_DAYS`, `APPROVAL_CONTENT_RETENTION_DAYS` (90),
`INTERACTION_CONTENT_RETENTION_DAYS` (90). A global `LEGAL_HOLD=true` refuses all
deletes and scrubs and writes a `held` run row. See
`docs/closure/transcript_inventory.md` for the authoritative map.

**Provisional G18/G19 numbers (R10-C, owner confirmation pending):** audit
details **365 days online then archive, never auto-deleted**; operator logs
**30 days, named operators only, redaction on by default**. These are policy
choices recorded for the owner, not approvals, and they do not close G18 or G19.
See "Provisional owner decisions" below.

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
6. **Retention horizon (G18) and log policy (G19):** a **provisional** decision
   is recorded below (365 days / 30 days); the owner must confirm the numbers and
   counsel must confirm they are lawful. **provisional decision recorded, owner
   confirmation pending; local legal advice required.**

## Provisional owner decisions (R10-C)

Recorded **2026-12-05**. These are **provisional** owner decisions. They are
**not approvals** and do **not** close G18 or G19. Status: **provisional decision
recorded, owner confirmation pending; local legal advice required.**

| Gap | Provisional decision | How it is implemented / controlled |
|---|---|---|
| G18 | Audit details: **365 days online, then archive; never deleted automatically.** | The application never deletes `audit_events` rows. Archival is an operator action (export to the approved archive store, then prune only under a separate approved procedure). `AUDIT_DETAILS_SCRUB_ENABLED` stays `false` by default; `LEGAL_HOLD=true` blocks scrubs. |
| G19 | Operator logs: **30 days retention; access limited to named operators; redaction on by default.** | Log retention is an **operator setting** (e.g. journald `MaxRetentionSec=30d`, or logrotate `maxage 30`). Access is a named group/ACL on the log sink. The application redacts by default; see the E3 runbook §9. |

The numbers are a policy choice, not a legal conclusion. Counsel must confirm
them for each market before the owner signs.

No legal conclusion is drawn here. This document is an input to that advice.

# Privacy notice — Helix-CX (English)

> **Self-prepared, not legal advice, not reviewed by a lawyer.**
> This is a template. The controller must complete the bracketed fields and have
> local counsel confirm the wording before it is shown to any real person.
> The legal characterisation of every statement below is **UNVERIFIED** — see
> `SOURCES.md`.

**Version:** 0.1 (draft, 2026-12-05)
**Controller:** `[LEGAL ENTITY NAME]`, `[ADDRESS]`, `[CONTACT EMAIL]`
**System:** Helix-CX, an on-premises Arabic contact-centre assistant operated by
the controller.

## What this notice covers

This notice describes what the Helix-CX system stores when you speak or chat
with it, why, for how long, and what you can ask us to do. It describes the
software as built. It is not a statement that the deployment is lawful in your
country.

## What we hold

| Data | Where it comes from | Why it is held |
|---|---|---|
| Your name, email, phone, language preference, tags | You, or an agent who registers you | To identify you and answer in your language |
| Chat messages, including any Arabic and English text variants | Your conversation | To answer you and keep a record of what was said |
| Voice transcripts | Speech-to-text of your call | Same as chat |
| Voice audio recordings | Your call, **only if the operator enabled audio storage** (off by default) | Quality review, if enabled |
| Actions the assistant proposed and who approved them | The system | To keep a human in control of consequential actions |
| Tool calls and their results | The system | To show what the assistant did |
| Support cases | You or an agent | To track an unresolved issue |
| Audit events | The system | Security and accountability |
| Consent decisions | You | To record what you agreed to |

We do **not** ask for national ID numbers, financial account numbers, health
data or precise location. If you volunteer such data in a conversation, it is
stored as part of that conversation until the retention period ends.

## How long we keep it

| Category | Default | Setting |
|---|---|---|
| Voice transcript and audio | 30 days | `VOICE_TRANSCRIPT_RETENTION_DAYS` |
| Chat messages and conversations | 90 days | `CHAT_RETENTION_DAYS` |
| Approval content | 90 days, then blanked; the row stays | `APPROVAL_CONTENT_RETENTION_DAYS` |
| Tool interaction content | 90 days, then blanked; the row stays | `INTERACTION_CONTENT_RETENTION_DAYS` |
| Internal dispatch records | 30 days | `OUTBOX_RETENTION_DAYS` |
| Audit events | 365 days online, then archive; not deleted automatically | provisional, owner-confirmed |
| Application logs | 30 days, redacted | provisional, owner-confirmed |

A legal hold (`LEGAL_HOLD=true`) suspends deletion and blanking while it is set.
The full mapping is in `RETENTION_SCHEDULE.md`.

## Who receives it

By default **nobody outside this host**: the deployment is on-premises and no
external speech or model provider is configured. If the operator configures an
external provider, the provider name, region and retention policy must be
recorded in `CROSS_BORDER_REGISTER.md` and this notice must be updated before
the provider is used.

## What you can ask for

| Request | How it is handled | Tool |
|---|---|---|
| A copy of your data | The operator runs a tenant-scoped export and gives you the JSON file | `python -m app.services.dsr export` |
| Correction | The operator updates your record | `PATCH /customers/{id}` |
| Erasure | The operator blanks your personal fields, removes stored audio, and keeps a ledger entry | `python -m app.services.dsr erase --apply` |
| Withdraw consent | The operator records the withdrawal; the history is kept | `python -m app.services.dsr consent --status withdrawn --apply` |

Erasure keeps the row skeleton and the audit trail. It removes names, contact
details, message text, approval content, tool content and case text, and it
unlinks stored audio. It does not rewrite accounting or security records that
the operator is separately required to keep.

To make a request, contact `[CONTACT EMAIL]`. We may need to verify that you are
the person the data is about.

## Complaints

`[COMPLAINT ROUTE — to be confirmed with local counsel]`

## Changes

The version and date at the top change whenever this notice changes. The
operator must give you the current version before collecting new data.

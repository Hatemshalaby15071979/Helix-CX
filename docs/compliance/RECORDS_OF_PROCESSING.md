# Records of processing activities (RoPA)

> **Self-prepared, not legal advice, not reviewed by a lawyer.**
> Column "Lawful basis" is **UNVERIFIED**: no official text was readable when
> this was written (`SOURCES.md`). Fill it only with a lawyer's confirmation.

**Controller:** `[LEGAL ENTITY NAME]`
**System:** Helix-CX, on-premises
**Version:** 0.1 (2026-12-05)

## Processing activities

| # | Purpose | Data subjects | Categories | Recipients | Transfers outside the host | Retention | Lawful basis | Where |
|---|---|---|---|---|---|---|---|---|
| P1 | Answer a customer in chat | Customers | Identity, contact, message text, language, tags | None by default | None by default | 90 days | UNVERIFIED | `messages`, `conversations` |
| P2 | Answer a customer by voice | Callers | Voice audio (optional), transcript, language | None by default | None by default | 30 days | UNVERIFIED | `messages`, `voice_sessions`, `voice_audio_artifacts` |
| P3 | Keep a human in control of consequential actions | Customers, staff | Proposed action, parameters, approver identity, notes | None | None | 90 days, then blanked | UNVERIFIED | `approvals` |
| P4 | Execute and audit tool calls | Customers, staff | Tool name, parameters, result, error | None | None | 90 days, then blanked | UNVERIFIED | `interactions` |
| P5 | Track unresolved issues | Customers | Case subject, description, resolution | None | None | Until closed + retention | UNVERIFIED | `support_cases` |
| P6 | Security and accountability | Staff, customers | Actor, action, resource, timestamp, IP | None | None | 365 days online, then archive | UNVERIFIED | `audit_events` |
| P7 | Record consent decisions | Customers | Purpose, status, timestamps, source | None | None | Life of the record | UNVERIFIED | `consent_records` |
| P8 | Handle data-subject requests | Customers | Request kind, counts, operator, timestamps | None | None | Life of the ledger | UNVERIFIED | `dsr_requests` |
| P9 | Operate the service | Staff | Account name, email, password hash, role | None | None | Account lifecycle | UNVERIFIED | `users`, `tenants`, `roles` |
| P10 | Deliver queued background work | None directly | Internal dispatch metadata | None | None | 30 days | n/a | `resume_dispatches` |

## Categories of personal data held

Identity (name, first/last, business name), contact (email, phone), content
(chat, transcript, case text), voice (audio if enabled), decisions (approvals,
consent), technical (IP in audit events, account metadata).

No special-category data is requested by design. A caller may volunteer health,
financial or identity numbers inside a conversation; those are then stored as
content until the retention window ends. This is the main residual risk in
`DPIA.md`.

## Organisational and technical measures

| Measure | Where |
|---|---|
| Tenant isolation by RLS plus an explicit tenant predicate | `backend/app/db/tenant_context.py`, every service query |
| Content blanking after the window, rows kept | `backend/app/services/retention.py` |
| Legal-hold kill switch | `LEGAL_HOLD` |
| Audit details sanitised (no content, no secrets) | `backend/app/services/audit.py` |
| Export/erasure/consent as operator CLI only | `backend/app/services/dsr.py` |
| Raw audio storage off by default | `VOICE_STORE_AUDIO=false` |
| Secrets from environment, never in the repo | `.env.example` placeholders only |

## Review

The controller reviews this record when a new processing purpose, a new data
category, or a new external provider is added. Each change updates the matrix
and the privacy notice in the same commit.

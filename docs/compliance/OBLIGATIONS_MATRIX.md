# OBLIGATIONS_MATRIX.md — control requirements → code → test

> **Self-prepared, not legal advice, not reviewed by a lawyer.**

## How to read this

Each row is a **control requirement**, not a proven legal obligation. Read
`SOURCES.md` first: the official texts for Egypt, Saudi Arabia and the UAE could
not be machine-read on 2026-12-05, so **every row's sourcing is `UNVERIFIED`**
and no article number is asserted anywhere.

The value of the table is the right-hand half: for each requirement, where the
control lives in the code and which test proves it still works.

Status legend for the **control** column:

| Status | Meaning |
|---|---|
| `IMPLEMENTED` | Control exists, has a named passing test, and the CI gate checks the test still exists |
| `PARTIAL` | Control exists in some form but a named gap remains |
| `MISSING` | No control in the product |
| `DOC_ONLY` | The artefact is a document, not code |

Data categories come from `docs/closure/DATA_PROTECTION_NOTES.md`.

## Matrix

| # | Control requirement | Source (all `UNVERIFIED`) | Data category | Control in Helix-CX | Code location | Test | Control status |
|---|---|---|---|---|---|---|---|
| 1 | Record the lawful basis / consent decision per purpose | Egypt PDPL 151/2020 — article UNVERIFIED; Saudi PDPL — UNVERIFIED; UAE FD-L 45/2021 — UNVERIFIED | Customer, voice, chat | `consent_records` table + `consent` CLI, grant/withdraw history | `backend/app/models/consent_record.py`; `backend/app/services/dsr.py` (`record_consent`) | `tests/test_dsr.py::test_consent_grant_then_withdraw` | `IMPLEMENTED` |
| 2 | Give the subject a copy of everything held about them | same, UNVERIFIED | All categories | `export` CLI, tenant-scoped, SHA-256 manifest, ledger row | `backend/app/services/dsr.py` (`export_subject`) | `tests/test_dsr.py::test_export_contains_all_categories` | `IMPLEMENTED` |
| 3 | Erase the subject's personal data on request | same, UNVERIFIED | All categories | `erase` CLI blanks text/JSON, unlinks audio, keeps rows for accountability | `backend/app/services/dsr.py` (`erase_subject`) | `tests/test_dsr.py::test_erasure_leaves_no_original_text` | `IMPLEMENTED` |
| 4 | Never act on one tenant's data from another tenant's context | same, UNVERIFIED | All categories | Explicit `tenant_id` predicate plus RLS context re-verification before every statement | `backend/app/services/dsr.py` (`_scoped`); `backend/app/db/tenant_context.py` | `tests/test_dsr.py::test_tenant_a_cannot_export_or_erase_tenant_b`; `tests/test_retention.py::test_tenant_a_cannot_delete_tenant_b_rows` | `IMPLEMENTED` |
| 5 | Honour a legal hold over erasure | same, UNVERIFIED | All categories | `LEGAL_HOLD=true` refuses delete and scrub | `backend/app/core/config.py`; `backend/app/services/dsr.py` | `tests/test_dsr.py::test_legal_hold_blocks_erasure`; `tests/test_g22_content_scrub.py::test_g22_legal_hold_blocks_delete_and_scrub` | `IMPLEMENTED` |
| 6 | Make a repeated request idempotent | operational expectation | All categories | `dsr_requests` ledger; second erasure returns `noop` | `backend/app/models/dsr_request.py`; `backend/app/services/dsr.py` | `tests/test_dsr.py::test_second_erasure_is_noop` | `IMPLEMENTED` |
| 7 | Correct inaccurate data | same, UNVERIFIED | Customer | `PATCH /customers/{id}` partial update | `backend/app/api/customers.py:96`; `backend/app/schemas/customer.py` | none dedicated — covered indirectly by `tests/test_api.py::test_foreign_customer_id_is_404` | `PARTIAL` |
| 8 | Restrict processing on request | same, UNVERIFIED | All categories | No per-subject restriction flag | — | — | `MISSING` |
| 9 | Object to processing / withdraw consent | same, UNVERIFIED | Voice, chat, marketing | Consent withdrawal only; no general objection workflow | `backend/app/services/dsr.py` | `tests/test_dsr.py::test_consent_grant_then_withdraw` | `PARTIAL` |
| 10 | Tell the subject what happens to their data | same, UNVERIFIED | All categories | Privacy notice, Arabic and English | `docs/compliance/PRIVACY_NOTICE.ar.md`; `docs/compliance/PRIVACY_NOTICE.en.md` | — | `DOC_ONLY` |
| 11 | Keep a record of processing activities | same, UNVERIFIED | All categories | RoPA | `docs/compliance/RECORDS_OF_PROCESSING.md` | — | `DOC_ONLY` |
| 12 | Assess high-risk processing before it starts | same, UNVERIFIED | Voice, biometric-adjacent | DPIA with residual-risk table | `docs/compliance/DPIA.md` | — | `DOC_ONLY` |
| 13 | Do not keep data longer than needed | same, UNVERIFIED | Voice, chat, approvals, interactions, outbox | Retention worker, per-category day settings, per-run audit | `backend/app/services/retention.py`; `backend/app/core/config.py` | `tests/test_retention.py::test_purges_old_keeps_recent_and_writes_audit`; `tests/test_retention.py::test_second_run_is_noop_and_reuses_window` | `IMPLEMENTED` |
| 14 | Publish the retention periods that match the code | same, UNVERIFIED | All categories | Retention schedule derived from settings | `docs/compliance/RETENTION_SCHEDULE.md` | — | `DOC_ONLY` |
| 15 | Notify the regulator and subjects after a breach | same, UNVERIFIED | All categories | Runbook with an explicit "clock to be confirmed" field; no automation | `docs/compliance/BREACH_RUNBOOK.md` | — | `PARTIAL` |
| 16 | Know what leaves the host | same, UNVERIFIED | Voice, model calls | Cross-border register; `VOICE_DATA_REGION`, `VOICE_PROVIDER_RETENTION_POLICY` | `docs/compliance/CROSS_BORDER_REGISTER.md`; `backend/app/core/config.py` | `tests/test_production_template_boot.py` (settings presence) | `PARTIAL` |
| 17 | Keep an accountability trail of data operations | same, UNVERIFIED | All categories | `audit_events`; `dsr_requests`; sanitised details | `backend/app/services/audit.py`; `backend/app/models/dsr_request.py` | `tests/test_audit_redaction.py::test_audit_details_do_not_carry_content_or_secrets` | `IMPLEMENTED` |
| 18 | Protect data in transit and at rest | same, UNVERIFIED | All categories | R12-C security self-assessment; R12-F local TLS and secrets | `docs/closure/PENTEST_PACK/`; `docs/closure/SELF_ASSESSMENT_SUMMARY.md` | see R12-C tracker | `PARTIAL` |
| 19 | Bind processors by contract | same, UNVERIFIED | Any external STT/TTS/model | No contract template; vendor register only | `docs/compliance/CROSS_BORDER_REGISTER.md` | — | `MISSING` |
| 20 | Handle children's data | same, UNVERIFIED | Voice, chat | No age gate or child-data policy | — | — | `MISSING` |
| 21 | Obtain consent before electronic marketing | same, UNVERIFIED | Customer contact data | Consent purpose exists; no marketing sender in the product | `backend/app/services/dsr.py` | `tests/test_dsr.py::test_consent_grant_then_withdraw` | `PARTIAL` |
| 22 | Give the owner a written risk acceptance for the pilot | operational requirement | All categories | Pilot consent, pilot terms, owner risk-acceptance form | `docs/compliance/PILOT_CONSENT.md`; `docs/compliance/PILOT_TERMS.md`; `docs/compliance/RISK_ACCEPTANCE.md` | — | `DOC_ONLY` |

## Summary

| Control status | Rows |
|---|---|
| `IMPLEMENTED` | 1, 2, 3, 4, 5, 6, 13, 17 |
| `PARTIAL` | 7, 9, 15, 16, 18, 21 |
| `MISSING` | 8, 19, 20 |
| `DOC_ONLY` | 10, 11, 12, 14, 22 |

The three `MISSING` controls are the honest gaps. None of them blocks Tier 1
(a closed pilot with consenting adults and synthetic data); all three block
Tier 2.

## The CI gate

`scripts/check_compliance_matrix.py` parses this table and fails if:

* a row marked `IMPLEMENTED` names no test, or
* the named test file or function no longer exists in `backend/tests/`.

It runs in `.github/workflows/ci.yml` after the lint steps. A control cannot be
downgraded silently: removing or renaming its test turns CI red until this
table is updated in the same commit.

## What would change a row from `UNVERIFIED`

Reading the official article. See `SOURCES.md` → "How to upgrade this file".

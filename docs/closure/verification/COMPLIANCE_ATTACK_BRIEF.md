# Compliance attack brief — the ten objections

> **Self-prepared, not legal advice, not reviewed by a lawyer.**

Written for the verification agent (R12-C) and for the owner's own reading. Each
item is an objection a regulator, a lawyer or a sceptical buyer would plausibly
raise against `docs/compliance/`. The "answer available today" column is what the
repository can actually show; "gap" is what it cannot.

| # | Objection | Answer available today | Gap |
|---|---|---|---|
| 1 | **"You cite no law."** Every row in the matrix says `UNVERIFIED`, so the pack is a control inventory, not a compliance position. | `SOURCES.md` records the exact fetch attempts and why each failed; nothing is invented. | No readable official text; no lawyer. This is the single biggest hole. |
| 2 | **"Erasure does not erase."** You keep the row, the audit event and the ledger entry, and you null a customer embedding but do not sweep document chunks or model checkpoints tied to the subject. | `tests/test_dsr.py::test_erasure_leaves_no_original_text` proves the named columns are blanked; the checkpoint purge is tested in `tests/test_retention.py`. | No sweep of `document_chunks`; no proof that an LLM provider forgot the text. `DPIA.md` D5 says so. |
| 3 | **"Consent is not consent."** A CLI row with a free-text `source` field is not evidence that a person freely gave specific, informed consent. | `consent_records` keeps purpose, status, timestamps and source; withdrawal keeps history. | No signed-form storage, no identity verification, no expiry of consent. |
| 4 | **"You cannot prove the export is complete."** The export covers the tables the code knows about; a future table added without updating `CUSTOMER_COLUMNS`/`export_subject` would be silently omitted. | The matrix row 2 test asserts every listed category is present. | No schema-drift test that fails when a new personal-data column appears. This is the best next fix. |
| 5 | **"Tenant isolation is asserted, not proven."** The SQLite tests prove the explicit predicate; RLS is proven separately. | `tests/test_dsr.py::test_tenant_a_cannot_export_or_erase_tenant_b`; `tests/test_retention.py::test_tenant_a_cannot_delete_tenant_b_rows`; `tests/test_phase10_rls.py`. | No automated matrix over *every* route and *every* tenant table yet — that is R12-C item 2. |
| 6 | **"Your breach clock is blank."** A runbook with `[CLOCK TO BE CONFIRMED]` cannot be operated in an incident. | The blank is deliberate and flagged; the operating rule is "treat every hour as counting". | No confirmed deadline for any jurisdiction; no notification template approved. |
| 7 | **"You have no processor contracts."** Matrix row 19 is `MISSING`. | Default deployment sends nothing externally, so there is no processor today. | The moment an external STT/TTS provider is enabled, the deployment is unlawful without a contract. |
| 8 | **"You process children's data."** No age gate, no child-data policy; matrix row 20 is `MISSING`. | `RISK_ACCEPTANCE.md` restricts the pilot to known adults who sign. | Nothing in the product prevents a minor from using it. |
| 9 | **"Your privacy notice is a template."** Controller name, contact and complaint route are bracketed; no lawyer reviewed it. | It is labelled a template and `UNVERIFIED`. | It cannot be shown to a real data subject as-is. |
| 10 | **"Self-assessment is not compliance."** Every gate here is `SELF-ASSESSED` at best, and the register is empty. | The vocabulary in `AGENTS.md` §1 forbids claiming otherwise; `SELF_ASSESSMENT_SUMMARY.md` lists exactly which independent sign-off replaces each item. | Tier 2 needs a lawyer, an independent security test and a human accessibility review. Nothing in this repository can close those. |

## What the verification agent should try to break

1. Add a new personal-data column to a model and confirm the export test does
   **not** notice (objection 4). If it does notice, say how.
2. Run the erasure twice concurrently and check the ledger for two `completed`
   rows (race on the idempotency check).
3. Export tenant A's subject while the session carries tenant B's HMAC token and
   confirm the runtime refuses rather than returning an empty set.
4. Set `LEGAL_HOLD` between the dry-run and the apply and confirm the apply is
   still refused.
5. Grep every export for a field that was not in `CUSTOMER_COLUMNS` and is still
   present in the payload.

## What this brief is not

It is not a legal opinion, and it does not rank the objections by legal weight.
It ranks them by how easily a reviewer would find them and how hard they are to
answer.

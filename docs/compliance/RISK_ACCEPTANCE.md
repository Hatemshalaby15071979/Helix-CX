# Risk acceptance — Tier 1 closed pilot

> **Self-prepared, not legal advice, not reviewed by a lawyer.**
> Signing this accepts **engineering** risk. It does not close any external gate,
> does not authorise commercial use, and does not make the system "production
> ready".

**Version:** 0.1 (2026-12-05)

## What is being accepted

Operation of Helix-CX as a **Tier 1 closed pilot**: a few consenting adults known
to the owner, on this machine, reachable only over the local network or VPN,
with synthetic or minimal-sensitivity data, no payment, no public exposure.

## Risks accepted

| # | Risk (from `DPIA.md`) | Why accepted for Tier 1 | Bound |
|---|---|---|---|
| D1 | A participant volunteers special-category data | Participants are known adults who are told not to; erasure tool exists | Only with participants who signed `PILOT_CONSENT.md` |
| D5 | Erasure may leave derived copies (checkpoints, document chunks) | No real customer data is present; checkpoint purge is tested | No real customer data |
| D8 | Operator could export the wrong subject | Single operator; every export writes a ledger row and a SHA-256 manifest | Owner reviews the ledger weekly |
| D9 | No age gate | Participants are known adults, 18+, and sign the consent form | No minors, no public access |
| D10 | An external provider could be enabled by mistake | Default is disabled; vendor register must be filled first | No external provider during the pilot |

## Risks NOT accepted

* Real customer data of any kind.
* Any paying user or commercial engagement.
* Public internet exposure.
* More than one operator, or an operator who has not read `BREACH_RUNBOOK.md`.
* Any claim of compliance, certification or legal approval.

## Conditions

1. The pilot runs only while `docs/compliance/OBLIGATIONS_MATRIX.md` shows no
   `IMPLEMENTED` row regressing to red CI.
2. `LEGAL_HOLD` is set the moment a complaint or incident is raised.
3. This acceptance expires **90 days** after signature, or immediately if the
   scope changes, whichever comes first.
4. Tier 2 requires a lawyer, an independent security test and a human
   accessibility review. This document cannot substitute for any of them.

## Signature

| Role | Name | Signature | Date | Expires |
|---|---|---|---|---|
| Owner / controller | | | | |

By signing, the owner confirms they have read `DPIA.md`, `SOURCES.md` and
`docs/closure/SELF_ASSESSMENT_SUMMARY.md`, and that the pilot stays inside the
Tier 1 boundary above.

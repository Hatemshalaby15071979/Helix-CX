# Data protection impact assessment (DPIA) — Helix-CX

> **Self-prepared, not legal advice, not reviewed by a lawyer.**
> This is a structured engineering assessment. It does not determine whether the
> processing is lawful, and it is not a substitute for the controller's own DPIA
> under any particular regime (`SOURCES.md`).

**Version:** 0.1 (2026-12-05)
**System:** Helix-CX, on-premises, Arabic contact-centre assistant
**Status:** `SELF-ASSESSED` — owner signature block at the end is empty

## 1. What the processing is

A customer chats with, or speaks to, an assistant. Speech is transcribed, an
answer is generated, and consequential actions (refunds, account changes) are
held for human approval. Conversations, transcripts, approvals, tool calls and
support cases are stored under per-tenant isolation with time-limited retention.

## 2. Why it is potentially high risk

| Trigger | Present? | Why |
|---|---|---|
| Systematic monitoring of a public area | No | No camera or location tracking |
| Large-scale special-category data | No by design, **yes in practice if callers volunteer it** | Free-text conversation is not filtered |
| Innovative technology | Yes | LLM-generated answers and speech synthesis |
| Decisions with legal effect | Mitigated | Consequential actions require human approval |
| Vulnerable subjects | Possible | No age gate (`MISSING`, matrix row 20) |
| Cross-border transfer | No by default | On-premises; external provider is opt-in |

## 3. Necessity and proportionality

| Question | Answer |
|---|---|
| Is each field needed for the purpose? | Mostly. `customers.custom_metadata` and `tags` are free-form and may collect more than needed — operators must not use them as a dumping ground. |
| Could the purpose be met with less data? | Yes for audio: `VOICE_STORE_AUDIO=false` by default and the transcript alone usually suffices. |
| Is retention minimised? | Yes: 30/90/90/90/30 days with a 365-day cap, enforced by a tested worker. |
| Are subjects told? | A notice exists (AR/EN) but has not been reviewed by a lawyer and the controller fields are blank. |

## 4. Risks and mitigations

| # | Risk | Likelihood | Impact | Mitigation in place | Residual |
|---|---|---|---|---|---|
| D1 | Caller volunteers health/financial/ID data; it is stored as content | Medium | High | Retention window; erasure tool; notice asks callers not to | **Medium** |
| D2 | Voice audio retained longer than needed | Low | Medium | Audio off by default; 30-day purge; tested | Low |
| D3 | One tenant reads another tenant's conversation | Low | High | RLS + HMAC tenant context + explicit predicate; cross-tenant tests | Low |
| D4 | Assistant takes a consequential action without a human | Low | High | Approval gate; approval-bound execution tests | Low |
| D5 | Erasure leaves copies in derived stores (checkpoints, embeddings) | Medium | High | Retention purges checkpoints with the conversation; customer embedding is nulled by erasure; **no sweep of document chunks tied to a subject** | **Medium** |
| D6 | Prompt injection causes data disclosure across records | Medium | High | Security hardening suite (Phase 3G/3H); R12-C re-tests | **Medium** |
| D7 | Audit or logs contain content or secrets | Low | High | Sanitised details; redaction tests | Low |
| D8 | Operator misuse of the export tool (wrong subject) | Medium | High | Tenant-scoped, ledger row, SHA-256 manifest; **no second-person approval step** | **Medium** |
| D9 | Child's data processed without a guardian | Unknown | High | No age gate | **High** |
| D10 | External STT/TTS provider receives audio | Low (off by default) | High | Register + settings; no contract template | **Medium** |

## 5. Residual risk statement

The design is defensible for a closed pilot with consenting adults and
synthetic or low-sensitivity data. It is **not** ready for unrestricted
commercial traffic: D1, D5, D8 and D9 are unresolved, and D9 in particular is a
`MISSING` control, not a tuning issue.

## 6. Consultation

No data subjects were consulted. No supervisory authority was consulted. No
lawyer reviewed this document.

## 7. Sign-off (left blank on purpose)

| Role | Name | Decision | Date |
|---|---|---|---|
| Controller | | | |
| Reviewer (if any) | | | |

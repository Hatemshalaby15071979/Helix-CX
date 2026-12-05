# PLAN_R12_SELF_ASSESSMENT.md — R12 self-assessment plan (owner instruction, 2026-12-05)

> **Saved per the owner's instruction** in the R12-F item of the staged closure
> plan: *"Save this message to docs/archive/PLAN_R12_SELF_ASSESSMENT.md and add a
> pointer in PLAN.md."*

This file is the **verbatim owner instruction** for stage R12 (self-assessment
substitutes for the unavailable external parties). It is archived here because
the active plan is [`PLAN.md`](../../PLAN.md) and archived plans are never to be
followed.

---

put that into the project as a status vocabulary so nothing gets overclaimed.

1. New status vocabulary
State	Meaning	Who can set it
OPEN	Nothing done	n/a
SELF-ASSESSED	Done by you and the agents, with evidence, not independent	Agent, with pasted evidence
INDEPENDENTLY_SIGNED	A third-party human signed it	Only the outside party

Every gate that needs an outside person moves from OPEN to SELF-ASSESSED and stops there.

2. What this lets you do, and what it doesn't
Tier	Allowed after the self-assessment	Not allowed
0: Portfolio and demo	Show the repo, run demos with synthetic data, present it on your profile	Real customer data
1: Closed friendly pilot	A few consenting people you know, on your own machine, LAN or VPN only, with a written risk-acceptance note	Public internet exposure, paying clients, sensitive data
2: Commercial use in Egypt or the Gulf	Still needs real legal advice, an independent security test and a human accessibility review	Cannot be reached by simulation

The honest statement for your profile: "engineering release candidate, fully self-assessed, with a documented path to independent sign-off." That is a strong, true claim.

3. Replacement table: every external party and its free substitute
External party	Free substitute	Evidence it produces	Stays open
Lawyer	Compliance-as-code: an obligations matrix built from the official law texts, each obligation mapped to a control, a code location and a CI test. Plus working data-subject export and erasure tools, a breach runbook, a privacy notice and a records-of-processing document.	Tests that fail if a control breaks	Legal interpretation (G18/G19, GPL, cross-border, licensing)
Penetration firm	Automated attack suite: OWASP ZAP (baseline and active scan), Semgrep, Trivy, bandit, JWT and WebSocket attack scripts, an automated cross-tenant matrix over every route and tenant table, and an API fuzzer. Then a second agent on a different model attacks it from a fresh session with no memory of building it.	Reproducible findings, fixes, retests	Human creativity and independence
Screen-reader reviewer	Your own test with Orca (free, already on Ubuntu GNOME), plus keyboard-only testing, axe and pa11y automation, and a recorded session.	Recording and checklist	A trained user's judgement
Native listeners	You rate Egyptian yourself. Add a second, different STT model as a machine cross-check. Flag Gulf as lower confidence.	Scores with stated bias	Gulf native judgement
Hosting provider and TLS	This machine, LAN or VPN only, with a local certificate authority (mkcert or step-ca), ufw firewall, secrets in files with strict permissions (or sops with age), local Prometheus and Grafana.	A validated single-node pilot	Real internet exposure
Backup and DR target	Encrypted dump (age) to a second disk or USB, restored into a throwaway container, with RPO/RTO measured by script. Read PLAN.md, AGENTS.md, CONSTITUTION.md. Same rules as always: evidence over assertion, small commits, no secrets, no weakened tests, CI green on the exact commit, one writing agent, verdict stays NO-GO. First finish the pending T1-T7 tasks if not done, then do this. Save this message to docs/archive/PLAN_R12_SELF_ASSESSMENT.md and add a pointer in PLAN.md.

PURPOSE: the owner cannot hire a lawyer, a penetration firm, reviewers or a hosting provider now. Replace each with a local, automated, clearly-labelled SELF-ASSESSMENT. Simulation never closes an independence gate.

HARD RULES FOR THIS PLAN
1. Gate states are only OPEN, SELF-ASSESSED, INDEPENDENTLY_SIGNED. You may set SELF-ASSESSED with pasted evidence. You may NEVER set INDEPENDENTLY_SIGNED, never sign the approval register, never write "production ready", "compliant", "certified" or "legally approved".
2. Legal content: every legal statement needs a quoted article from the OFFICIAL text with its URL (fetch it; do not use memory). Unsourced = UNVERIFIED. No legal conclusions, only "obligation -> control -> test". Every legal document carries the header: "Self-prepared, not legal advice, not reviewed by a lawyer."
3. Everything runs on localhost against synthetic tenants and data. Never scan or attack anything outside this machine. No public exposure. No system-wide installs without telling me what and why first; prefer containers. Tell me download sizes first.
4. Findings get numbered, fixed in small commits with a retest, and tracked in docs/closure/PENTEST_PACK/REMEDIATION_TRACKING.md.

R12-A STATUS MODEL. Add the three-state vocabulary and the Tier table (Tier 0 portfolio/demo with synthetic data; Tier 1 closed friendly pilot, LAN/VPN only, consenting users, written risk acceptance; Tier 2 commercial use, requires real independent sign-offs) to PLAN.md, AGENTS.md, README, the audit and Phase 13 doc. Update PLAN.md section 1 so gates 3 to 7 each show OPEN -> SELF-ASSESSED -> INDEPENDENTLY_SIGNED. Permitted README status: "Engineering release candidate with a documented production gate process; self-assessed; NOT deployed; independent sign-offs open."

R12-B COMPLIANCE-AS-CODE (the lawyer simulation).
 1. Fetch the official texts for Egypt (Personal Data Protection Law 151/2020 and its executive regulations if published), Saudi PDPL and its implementing regulations, UAE federal data protection law. Store only article citations and short quotes (under 15 words each) with URLs in docs/compliance/SOURCES.md; no copied full texts.
 2. docs/compliance/OBLIGATIONS_MATRIX.md: columns obligation | source article+URL | applies to which data category | control in Helix-CX | code location | test name | status (IMPLEMENTED / PARTIAL / MISSING / UNVERIFIED). Use docs/closure/DATA_PROTECTION_NOTES.md as the data inventory.
 3. Implement what the matrix shows as MISSING and technically needed, as operator CLI tools (not public endpoints), tenant-scoped under RLS with dry-run: (a) data-subject EXPORT of everything held about one subject (voice, transcripts, chat, approvals, interactions, audit references), (b) data-subject ERASURE/scrub across the same tables honouring LEGAL_HOLD, (c) consent record capture if absent (check first and report). New Alembic revision only if needed; single head; test fresh, upgrade, downgrade/upgrade. CI tests: export contains all categories; erasure leaves no original text; tenant A can never export or erase tenant B; legal hold blocks erasure; second run no-op.
 4. Documents (template headers as above): privacy notice (Arabic and English), records of processing, DPIA, retention schedule (matching the code), breach-response runbook with an explicit notification clock to be confirmed per jurisdiction, cross-border/vendor register (state what leaves the host: expected nothing), pilot consent form and pilot terms for friendly users, plus a risk-acceptance form for the owner to sign.
 5. A CI job that fails if any IMPLEMENTED row loses its test.
 6. Adversarial pass: write docs/closure/verification/COMPLIANCE_ATTACK_BRIEF.md for the verification agent: list the 10 most likely ways a regulator or lawyer would say this fails.

R12-C AUTOMATED SECURITY ASSESSMENT (the pentest simulation), all against the local smoke stack with synthetic tenants A and B:
 1. OWASP ZAP baseline and active scan (container, localhost only), Semgrep, Trivy (image and filesystem), bandit, gitleaks, pip-audit, a headers/CSP check, and an API fuzzer driven by the OpenAPI schema (e.g. Schemathesis) enabled in a test configuration only.
 2. Cross-tenant matrix: auto-enumerate EVERY route and EVERY tenant table; for each, call with tenant B credentials against tenant A object ids and assert denial; direct SQL as the runtime role with tenant B context against tenant A rows. Fail CI if a new route is not covered.
 3. Auth and token attacks (script them): alg=none, algorithm confusion, expired/future iat, wrong type, tampered claims, refresh-token reuse, brute force against the throttle, header spoofing of client IP and tenant, HMAC tenant-token forgery attempts, WebSocket origin and ticket reuse, SSRF through provider URLs, prompt-injection and tool-approval bypass corpus, file-upload abuse, error and log leakage greps for secrets.
 4. Triage every finding with severity, fix, retest, tracker row. Report counts per severity and what remains.
 5. Write docs/closure/verification/SECURITY_ATTACK_BRIEF.md for a second agent on a different model, fresh session, who gets only the repo, THREAT_MODEL.md and this brief, and writes its own attack report under docs/closure/verification/. Do not tell it what you found. After it reports, triage its findings the same way.
 6. Label all results "automated and cross-agent self-assessment, not independent human testing". Security gate becomes SELF-ASSESSED only if no unmitigated critical/high remains.

R12-D ACCESSIBILITY SELF-TEST. (a) Automated: axe and pa11y through Playwright across all 18 workflows, Arabic RTL and English LTR, plus keyboard-only traversal tests. (b) Write docs/closure/E2_SELF_TEST_GUIDE.md: a step-by-step script for the owner to run all 18 workflows with Orca and Firefox on this machine, with the expected spoken output per step, a result table, how to record screen and audio, and how to capture Orca's speech/debug log (verify the exact flags from Orca's own documentation). Do not fill in results yourself. State the bias: developer self-test, not a trained user. Gate becomes SELF-ASSESSED only after the owner's filled table exists.

R12-E SPEECH QUALITY WITHOUT LISTENERS. Add a second, different-family STT as a machine cross-check (verify its licence and Arabic support from its own docs; tell me the size first) and report agreement against the primary STT on TTS output for all three dialects. Prepare the owner's Egyptian listening sheet from E1_TTS_LISTENING_PROTOCOL.md. Mark Gulf results "low confidence, no native rater". Do not change thresholds.

R12-F SELF-HOSTED PILOT (E3/E4 substitute), this host only, LAN/VPN only, no public exposure: TLS from a local CA (mkcert or step-ca; tell me before installing), ufw rules documented and tested, secrets from files with 0600 permissions or sops+age, local Prometheus and Grafana with the repo dashboards and one tested alert, health endpoints verified, encrypted backup (age) to a second disk path, scripts/restore_rehearsal.sh into a throwaway isolated container with measured RPO and RTO and RLS/integrity checks, retention loop confirmed running. Paste outputs. E3/E4 become SELF-ASSESSED only with the measured numbers.

R12-G CONSOLIDATION. Update the ledger, audit, PLAN.md, AGENTS.md, README. Produce docs/closure/SELF_ASSESSMENT_SUMMARY.md: per gate, state, evidence links, residual risk, and a "path to Tier 2" list that names exactly which independent sign-off replaces each self-assessment (lawyer, pentest firm, human reviewer, native listeners, provider), with the preparation already done. Run check_docs_links.py, push, wait for green CI on the exact commit. Print the acceptance table, finding counts by severity with fix status, new findings, NOT VERIFIED, and a plain-language summary of which Tier the project qualifies for today. Then stop and wait for me.

---

## R12 status model — summary for the project files

- Gate states: **OPEN**, **SELF-ASSESSED**, **INDEPENDENTLY_SIGNED**.
- SELF-ASSESSED is set only by an agent, with pasted evidence; INDEPENDENTLY_SIGNED only by the outside party.
- No simulation closes an independence gate.
- Tiers: 0 (portfolio/demo, synthetic), 1 (closed friendly pilot, LAN/VPN, consenting, risk acceptance), 2 (commercial Egypt/Gulf — requires real legal advice, independent security test, human accessibility review).
- Honest profile statement: "Engineering release candidate, fully self-assessed, with a documented path to independent sign-off."

## R12 stage map

| Stage | Name | Replaces | Independence gate |
|---|---|---|---|
| R12-A | Status vocabulary | — | Vocabulary + Tier + gate transitions added |
| R12-B | Compliance-as-code | Lawyer | Legal interpretation |
| R12-C | Automated security assessment | Penetration firm | Human creativity/independence |
| R12-D | Accessibility self-test | Screen-reader reviewer | Trained user judgement |
| R12-E | Speech quality without listeners | Native listeners | Native judgement |
| R12-F | Self-hosted pilot | Hosting/DR | Real exposure |
| R12-G | Consolidation | — | Final summary + stop for owner |

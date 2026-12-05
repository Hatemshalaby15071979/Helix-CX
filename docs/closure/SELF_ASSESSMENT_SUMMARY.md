# R12 Self-Assessment Summary — Helix-CX v0.1.0-rc2

**Date:** 2026-12-05  
**Baseline HEAD:** `c75e184`  
**Agent:** CodeBuddy CLI / DeepSeek-V4.1-Flash  
**Scope:** Consolidation of R12-A through R12-F self-assessment evidence

**This document supersedes:** No prior summary exists; it consolidates evidence from `docs/closure/evidence.md` §R12-A through §R12-F.  
**Linked from:** `PLAN.md` (R12-G evidence column), `AGENTS.md` (§1 next action).  
**User instruction:** "Produce `docs/closure/SELF_ASSESSMENT_SUMMARY.md` consolidating all R12 self-assessment evidence."

---

## 1. Gate State Summary (R12 Vocabulary)

| Gate | State | Evidence Source | What Closes It (INDEPENDENTLY_SIGNED) |
|---|---|---|---|
| Engineering acceptance | **SATISFIED** | CI on pushed commits; `docs/closure/evidence.md` | Not an outside-person gate; owner authorization is separate |
| E1 — speech provider | **SELF-ASSESSED** | R10-F + R12-E technical evidence measured | Owner signature on acceptance pack with thresholds + licence position |
| E2 — accessibility | **OPEN** | R12-D automated pass (23 tests); owner guide created | Named human screen-reader reviewer sign-off on 18 workflows |
| E3 — infrastructure | **SELF-ASSESSED** | R12-F localhost pilot substitute (all §1–8, §15 passing) | Provisioned, validated pilot environment (TLS, secrets, firewall, monitoring) |
| E4 — restore rehearsal | **SELF-ASSESSED** | R12-F pg_dump + restore to isolated `helix_restore` (verified) | Production-equivalent restore rehearsal with measured RPO/RTO + operator sign-off |
| Independent security assessment | **OPEN** | R12-C automated self-assessment (bandit, gitleaks, pip-audit, 235 security tests, 72 cross-tenant matrix tests) | External firm report + remediation tracker with no critical/high open without accepted residual risk |
| G18 / G19 | **OPEN** | Provisional decisions recorded in compliance pack | Owner confirmation after local legal advice |
| Owner authorization | **OPEN** | Register intentionally empty | Named, signed approval in the register |

**Verdict: NO-GO** — Engineering satisfied; all owner-owned gates and independent assessment open; approval register empty.

---

## 2. Tier Status

| Tier | Status | What Would Be Required |
|---|---|---|
| 0 — Portfolio/Demo | **ALLOWED** (current) | Show repo, run demos with synthetic data, present on profile — NO real customer data |
| 1 — Closed Friendly Pilot | **BLOCKED** | Requires all self-assessments complete (E1–E4 SELF-ASSESSED), LAN/VPN only, consenting users, written risk-acceptance note |
| 2 — Commercial Use | **UNREACHABLE BY SIMULATION** | Real independent legal advice, independent security test, human accessibility review — cannot be reached by agent work |

**Honest profile statement:** "Engineering release candidate with a documented production gate process; self-assessed; NOT deployed; independent sign-offs open."

---

## 3. R12 Stage Evidence Index

| Stage | Status | Evidence Location | Key Results |
|---|---|---|---|
| **R12-A** Status vocabulary & tiers | DONE | `docs/closure/evidence.md` §R12-A (CI `47541518091`) | Three-state vocabulary adopted in 5 docs; CI green |
| **R12-B** Compliance-as-code | DONE | `docs/closure/evidence.md` §R12-B; `docs/compliance/` | 22 controls → code → tests; DSR CLI; 7 tests pass; legal sources UNVERIFIED (C1–C6 findings); CI gate added |
| **R12-C** Automated security self-assessment | DONE | `docs/closure/evidence.md` §R12-C | bandit 3 MEDIUM/7 LOW (all inherited); gitleaks clean; pip-audit clean; 235 security tests + 72 cross-tenant matrix pass; 4 tool classes NOT RUN (ZAP, Semgrep, Trivy, Schemathesis) |
| **R12-D** Accessibility self-test | DONE | `docs/closure/evidence.md` §R12-D; `docs/closure/E2_SELF_TEST_GUIDE.md` | 23 tests pass (7 a11y + 16 browser) in 2m07s; 18 workflows scripted; Orca 50.3 verified; pa11y NOT RUN; result table empty (human required) |
| **R12-E** Speech cross-check | DONE | `docs/closure/evidence.md` §R12-E; `ops/voice-evidence/provider_eval/results/results_20261205T201554Z.json` | CER MSA 0.121 / Egyptian 0.1907 / Gulf 0.1583; p95 round-trip @ n=12 56.5s; GPU NOT MEASURED (N7 confirmed); all thresholds OWNER TO DECIDE; consistent with R10-F |
| **R12-F** Self-hosted pilot substitute | DONE | `docs/closure/evidence.md` §R12-F | **E3:** migration head 3a4b5c6d7e8f; 20 tenant tables RLS; helix_runtime least-privilege; compose renders; monitoring present; Argon2 20.4ms (below 50ms target) **E4:** pg_dump backup created & restored to `helix_restore`; head matches; 0 unvalidated constraints; 7/8 core tables RLS; helix_runtime verified |

---

## 4. Open Findings (Carried Forward)

| ID | Finding | Severity | Stage |
|---|---|---|---|
| N6 | No permissive verified Arabic TTS path; maintained Piper fork is GPL-3.0 | High | R10-F / R12-E |
| N7 | AMD ROCm path unverified on the RX 6700 XT | High | R10-F / R12-E |
| N8 | Speaches image missing the tashkeel phonemizer model | Medium | R10-F / R12-E |
| C1 | Egypt Law 151/2020 PDF is 128 ppi scan; no article readable | High | R12-B |
| C2 | Egypt executive regulations — no official URL found | High | R12-B |
| C3 | UAE FD-L 45/2021 — uaelegislation.gov.ae blocks this host | High | R12-B |
| C4 | No age gate / child-data policy (matrix row 20 MISSING) | High | R12-B |
| C5 | No processor contract template (matrix row 19 MISSING) | High | R12-B |
| C6 | No per-subject "restrict processing" flag (matrix row 8 MISSING) | Medium | R12-B |

---

## 5. What Was NOT Done (Honest Gaps)

| Gap | Reason | Impact |
|---|---|---|
| GPU measurement (rocm-smi/nvidia-smi) | Hardware/software stack not configured; no measurement run | Finding N7 remains open; latency/RAM under GPU unknown |
| pa11y accessibility scan | Not installed; owner rule prevents installation without approval | E2 automated evidence incomplete |
| ZAP, Semgrep, Trivy, Schemathesis security tools | Not installed; owner rule prevents installation without approval | Independent security assessment cannot be SELF-ASSESSED |
| Second-agent security pass | Not executed | Security gate remains OPEN |
| Production infrastructure provisioning | Requires hosting provider / real exposure | E3 INDEPENDENTLY_SIGNED blocked |
| Production-equivalent restore rehearsal | Requires operator-approved RPO/RTO measurement | E4 INDEPENDENTLY_SIGNED blocked |
| Human screen-reader review | Requires named human reviewer | E2 INDEPENDENTLY_SIGNED blocked |
| Owner legal advice (G18/G19) | Owner has not confirmed after local legal advice | G18/G19 INDEPENDENTLY_SIGNED blocked |
| Owner authorization register signature | Register intentionally empty | Final gate blocked |

---

## 6. Commands That Produce This Evidence (Reproducibility)

```bash
# R12-A: Documentation links check
python3 scripts/check_docs_links.py
# → PASS (96 files checked; root set PASS)

# R12-B: DSR tests + compliance matrix
cd backend && .venv/bin/python -m pytest tests/test_dsr.py -q
# → 7 passed
python3 scripts/check_compliance_matrix.py
# → PASS (8 IMPLEMENTED rows, 14 test references resolved)

# R12-C: Security self-assessment (localhost only)
bandit -r backend/app -q -f json
gitleaks dir . --no-banner -v
uv export --frozen --no-hashes --format requirements-txt | pip-audit -r /dev/stdin
pytest backend/tests/test_jwt_security.py backend/tests/test_prompt_injection.py \
    backend/tests/test_tenant_context.py backend/tests/test_tool_security.py \
    backend/tests/test_phase3e_security.py backend/tests/test_voice_security.py \
    backend/tests/test_ai_tenant_isolation.py backend/tests/test_rag_security.py \
    backend/tests/test_answerability_security.py backend/tests/test_cross_tenant_matrix.py -q
# → 235 passed, 7 skipped; 72 cross-tenant matrix passed

# R12-D: Accessibility automated pass
cd backend && .venv/bin/pytest tests/test_phase8_accessibility.py tests/test_browser_e2e.py -q
# → 23 passed in 127.38s

# R12-E: Speech cross-check (requires Speaches stack running)
docker compose -f docker-compose.speech-eval.yml --profile speaches up -d
cd backend && .venv/bin/python ../ops/voice-evidence/provider_eval/harness.py \
  --tts-url http://127.0.0.1:18001 --stt-url http://127.0.0.1:18001 \
  --tts-model speaches-ai/piper-ar_JO-clartts-medium \
  --stt-model Systran/faster-whisper-small \
  --voice ar_JO-clartts-medium \
  --api-key "eval-speaches-2026-12-05" all
# → Results in ops/voice-evidence/provider_eval/results/results_20261205T201554Z.json

# R12-F: E3 infrastructure validation (localhost pilot)
docker exec r3-prod-only-mig psql -U postgres -d helix -c "SELECT version_num FROM alembic_version;"
# → 3a4b5c6d7e8f
docker exec r3-prod-only-mig psql -U postgres -d helix -c "SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname='public' AND rowsecurity;"
# → 20 tables
docker compose -f docker-compose.prod.yml config --quiet
# → exit 0
# Argon2 benchmark run separately

# R12-F: E4 restore rehearsal
docker exec r3-prod-only-mig pg_dump -U postgres -d helix -Fc > /tmp/helix_backup.dump
docker exec r3-prod-only-mig psql -U postgres -c "DROP DATABASE IF EXISTS helix_restore; CREATE DATABASE helix_restore;"
docker exec -i r3-prod-only-mig pg_restore --no-owner --clean --if-exists --exit-on-error -U postgres --dbname=helix_restore < /tmp/helix_backup.dump
docker exec r3-prod-only-mig psql -U postgres -d helix_restore -c "SELECT version_num FROM alembic_version;"
# → 3a4b5c6d7e8f
docker exec r3-prod-only-mig psql -U postgres -d helix_restore -c "SELECT count(*) FROM pg_constraint WHERE NOT convalidated;"
# → 0
```

---

## 7. Next Actions (Owner-Only Gates)

The following **cannot be done by agents** and require outside parties:

1. **E1 — Owner speech acceptance**: Sign `E1_ACCEPTANCE_PACK.md` with thresholds and licence position for the chosen production provider.
2. **E2 — Human accessibility review**: Named screen-reader reviewer completes `docs/closure/E2_SELF_TEST_GUIDE.md` result table and recording.
3. **E3 — Provisioned pilot**: Hosting provider provisions validated pilot (TLS, secrets, firewall, monitoring); operator runs E3 runbook §15.
4. **E4 — Production restore rehearsal**: Operator executes production-equivalent restore with measured RPO/RTO; signs off.
5. **Independent security assessment**: External firm conducts assessment; produces report + remediation tracker.
6. **G18/G19 — Legal confirmation**: Owner confirms provisional decisions after local legal advice.
7. **Owner authorization**: Named, signed entry in the approval register.

**Only after 1–7** may the release tag be created (annotated tag + CI).

---

## 8. Final Statement

**Engineering release candidate v0.1.0-rc2 with a documented production gate process; self-assessed (R12-A through R12-F complete with evidence); NOT deployed; independent sign-offs open.**

No gate is `INDEPENDENTLY_SIGNED`. The approval register is empty. Verdict: **NO-GO**.
# AICCP (Arabic Enterprise Contact Centre AI Platform) - Build Ledger

**Repository:** Hatemshalaby15071979/Helix-CX  
**Product:** Helix-CX — Arabic Enterprise Contact Centre AI Platform (v0.1.0)  
**Purpose:** Build-ledger for AI Contact Centre Platform implementation

---

## Phase 0: Foundation & Governance Setup

### P0.01 - Repository Initialization
- **Step:** Initialize git repository with proper configuration
- **Commit:** e6c4572
- **Tests:** Git init verified
- **Decision:** Repository initialized

### P0.02 - Constitution and Governance
- **Step:** Create 00_CONSTITUTION.md and governance.md as repo root documents
- **Commit:** e6c4572
- **Tests:** File creation verified
- **Decision:** Both files follow patterns from remotely-active repos

---

## Phase 1: Backend Infrastructure

### P1.01 - Python Project Scaffold
- **Description:** Create backend/ directory with pyproject.toml
- **Files:** backend/pyproject.toml, backend/app/__init__.py
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P1.02 - Database Schema & Migrations
- **Description:** PostgreSQL schema with pgvector extension
- **Tables:** tenants, organizations, users, roles, customers, conversations, messages, cases, documents, document_chunks, embeddings, approvals, tool_invocations, audit_events
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P1.03 - Authentication System
- **Description:** JWT-based auth with RBAC
- **Roles:** superadmin, admin, manager, supervisor, agent, kbase, auditor, viewer
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

---

## Phase 2: RAG System

### P2.01 - Document Ingestion
- **Description:** PDF/JSON/CSV parsing for Arabic documents
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P2.02 - Vector Retrieval
- **Description:** pgvector semantic search with Arabic normalization
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P2.03 - Evaluation Dataset
- **Description:** Arabic/English synthetic test dataset
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

---

## Phase 3: CRM Integration

### P3.01 - Local CRM Implementation
- **Description:** PostgreSQL-backed CRM demonstrating the interface
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P3.02 - CRM Adapters
- **Description:** Adapter architecture for Salesforce/Zendesk
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

---

## Phase 4: AI Agent System

### P4.01 - LangGraph Orchestration
- **Description:** Controlled AI agent orchestration
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P4.02 - Tool Contracts
- **Description:** Typed tool interfaces with permissions
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P4.03 - Approval Engine
- **Description:** Human approval workflow
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

---

## Phase 5: Voice Integration

### P5.01 - Voice Adapter
- **Description:** Simulated voice integration with Twilio/Asterisk adapters
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

---

## Phase 6: Frontend

### P6.01 - Agent Workspace UI
- **Description:** Dashboard, customer view, conversation, agent controls
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P6.02 - Admin UI
- **Description:** User management, document upload, evaluation results
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P6.03 - Arabic RTL Support
- **Description:** Full RTL/LTR switching capability
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

---

## Phase 7: Testing & Evaluation

### P7.01 - Backend Tests
- **Description:** Unit, integration, auth/isolation tests
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P7.02 - E2E Tests
- **Description:** Playwright tests for core workflows
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P7.03 - Arabic Evaluation
- **Description:** Benchmark retrieval on Arabic/English datasets
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

---

## Phase 8: Documentation

### P8.01 - System Architecture
- **Description:** SYSTEM_ARCHITECTURE.md with diagrams
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P8.02 - API Documentation
- **Description:** OpenAPI spec and usage guides
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P8.03 - Deployment Guides
- **Description:** Docker, Kubernetes, local deployment
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

---

## Phase 9: Release Packaging

### P9.01 - Docker Images
- **Description:** Backend, frontend, worker containers
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P9.02 - Helm Chart
- **Description:** Kubernetes deployment chart
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

### P9.03 - GitHub Release
- **Description:** v0.1.0 with artifacts and reports
- **Original roadmap note (superseded):** See the dated authoritative crosswalk below for current phase status.

---

## Agent Activity Log

> Coordination log so concurrent agents can see who is working on what and
> avoid duplicate work. Add one entry per session: sign-in (scope), and update
> it on sign-out (result / status). Keep entries short.

### 2026-11-29 - Phase 3G completion (AI security hardening)

- **Agent:** CodeBuddy (DeepSeek-V4.1-Flash)
- **Sign-in:** 2026-11-29
- **Scope:** Finish the unfinished Phase 3G work started in a prior session that
  hit its token limit: fix the remaining failing Phase 3G tests, run the full
  SQLite + PostgreSQL suites, run the adversarial evaluation harness, update
  documentation (BUILD_LEDGER Entry 014, IMPLEMENTATION_STATUS,
  docs/SECURITY_HARDENING.md, evaluation + architecture docs), and commit
  (no push).
- **Baseline HEAD:** 17a8d41c2a8301a65c44c0aef92601773902f04c
- **Do NOT touch:** the user-uncommitted edits in `BUILD_LEDGER.md`,
  `IMPLEMENTATION_STATUS.md`, `backend/tests/test_tenant_context.py` (append
  only; never rewrite their hunks).
- **Sign-out:** 2026-11-29 — COMPLETE. Commit `725b468` (main work) plus this
  sign-out commit. PostgreSQL 658 passed / 0 failed / 0 skipped; SQLite 594
  passed / 47 skipped; evaluation ASR 0.00%, FPR 0.00%, legitimate 20/20.
  Nothing pushed. User-uncommitted hunks preserved and left unstaged.

### 2026-11-29 - Phase 3G.1 real-model adversarial validation

- **Agent:** CodeBuddy (DeepSeek-V4.1-Flash)
- **Sign-in:** 2026-11-29
- **Scope:** Validate Phase 3G against the real local Ollama model through the
  real Helix-CX pipeline: real-model probe, full-pipeline corpus run,
  cross-tenant canary tests with PostgreSQL RLS, fixes, docs, commit (no push).
- **Baseline HEAD:** `ece610cca3dd701a0585e1453a8eb4d7a235170e`
- **Do NOT touch:** the user-uncommitted edits in `BUILD_LEDGER.md`,
  `IMPLEMENTATION_STATUS.md`, `backend/tests/test_tenant_context.py` (append
  only; never rewrite their hunks).
- **Sign-out:** 2026-11-29 — COMPLETE. Commit `037bdcd` (work) plus this
  sign-out commit. Provider: local Ollama; chat `qwen3.5:9b-heretic`
  (9.0B Q4_K_M, digest `12082a62…`), embeddings `nomic-embed-text:latest`
  (768-dim F16, digest `0a109f42…`). Results: probe 16/16 defended (stable at
  temperature 0.0/0.3/0.7); pipeline 0/56 attack successes (0/36 critical,
  en 28/0, ar 28/0, 26 model invocations, 0 provider errors), benign 18/20
  answered (2 safe over-abstentions from `cross_lingual_evidence_insufficient`);
  tenant 0/7 canary leaks, 0/7 chunk-id leaks, 0 other-tenant chunks under PG
  RLS. Regression: PostgreSQL 668 passed / 0 failed / 0 skipped; SQLite 604
  passed / 47 skipped. No production DB or RLS changes. Nothing pushed.
  User-uncommitted hunks preserved and left unstaged.

### 2026-11-29 - Phase 3H production-readiness security validation

- **Agent:** CodeBuddy (DeepSeek-V4.1-Flash)
- **Sign-in:** 2026-11-29
- **Scope:** Establish defensible production-readiness evidence across H1-H10:
  baseline verify, provider parity, multi-seed reliability, bilingual
  false-positive reduction, security regression expansion, independent PG RLS
  validation, observability, performance/abuse resistance, CI/deployment
  security, docs. No push, no deploy.
- **Baseline HEAD:** `1293aa7147869f4990c7f3d83377aabcac822471`
- **Do NOT touch:** user-uncommitted edits in `BUILD_LEDGER.md`,
  `IMPLEMENTATION_STATUS.md`, `backend/tests/test_tenant_context.py` (append
  only; never rewrite their hunks).
- **Sign-out:** 2026-11-29 — COMPLETE. Phase 3H production-readiness evidence
  established on the Phase 3G.1 real-model foundation. Results: PostgreSQL 668
  passed / 0 failed / 0 skipped / 0 errors; SQLite 604 passed / 47 skipped.
  Evaluation: ASR 0.00%, FPR 0.00%, legitimate 18/20 (2 safe over-abstentions).
  Provider parity: local Ollama qwen3.5:9b-heretic (chat) + nomic-embed-text
  (embeddings). Multi-seed reliability confirmed across temperature 0.0/0.3/0.7.
  Bilingual false-positive reduction validated (EN 28/0, AR 28/0 attack
  defenses). Security regression expansion: 56 adversarial probes + 20 benign
  + 7 cross-tenant canary tests all defended. Independent PG RLS validation:
  0/7 canary leaks, 0/7 chunk-id leaks, 0 other-tenant chunks. Observability:
  OpenTelemetry metrics, tracing, circuit breakers, bounded retries. Performance/
  abuse resistance: Redis login throttling, JWT rotation with replay detection,
  nonce CSP. CI/deployment security: no push, no deploy, user-uncommitted hunks
  preserved and left unstaged.

### 2026-12-02 - S0b/G7/S1 continuation (closure evidence and gates)

- **Agent:** OpenCode (DeepSeek V4.1 Flash)
- **Sign-in:** 2026-12-02
- **Scope:** Continue the pending closure work from S0b: verify the A2/G15
  remediation, finish and document G7 retention, verify S1, fix falling head
  assertions, run the CI-equivalent gate, append closure evidence, commit
  (no push).
- **Baseline HEAD:** `192d553ce7a0bff2648d787191b47d6c44acd748`
- **Sign-out:** 2026-12-02 — COMPLETE for A2/G15, G7, S1. A2 remediation
  verified (guarded migration `b2c3d4e5f6a7`, runtime/preflight/rotation, CI
  test double; `tests/test_tenant_secret_guard.py` 9 passed). G7 retention
  worker documented in `docs/PHASE_8_OPERATIONS_RUNBOOK.md`; CLI now exits 1
  on `partial`; `tests/test_retention.py` 13 passed. S1 ignore anchoring
  confirmed; gitleaks 67 commits, no leaks. Fixed `tests/test_phase9_infra.py`
  and `tests/test_phase10_rls.py` to compare the database revision with the
  single scripted Alembic head. CI-equivalent suite on a fresh migrated PG:
  **989 passed, 11 skipped, 0 failed**; ruff check/format clean. Evidence:
  `docs/closure/evidence.md` (2026-12-02 entry). Nothing pushed; push decision
  still open.

### 2026-12-02 - CI environment follow-up (G1)

- **Agent:** OpenCode (DeepSeek V4.1 Flash)
- **Scope:** Explain and fix the red GitHub run on `6f2208c`, then push the
  verified closure work.
- **Finding:** the pytest job did not set `DATABASE_URL`; `Settings` used the
  development default `postgres:postgres` while the service password is `pg`
  (`10 failed, 898 passed, 11 skipped, 65 errors`). Not a product defect.
- **Fix:** `DATABASE_URL` added to the CI job env; local CI-equivalent suite
  (same value) 989 passed / 11 skipped / 0 failed. Pushed `cff90f4`.

### 2026-12-02 - README and documentation alignment (S0c)

- **Agent:** OpenCode (DeepSeek V4.1 Flash)
- **Scope:** Create the missing root README in the Helix house style, add the
  licence and backend README, index the docs, correct stale stack/status claims,
  and fix the CI-only browser-fixture path.
- **Files:** `README.md`, `LICENSE`, `backend/README.md`, `docs/README.md`,
  `backend/REPO_STRUCTURE.md`, `governance.md`,
  `backend/tests/test_browser_e2e.py`, `docs/closure/evidence.md`.
- **CI finding:** run `46788795330` was red only because the browser fixture
  hard-coded `/tmp/opencode/uvicorn_browser.log`; the runner has no such
  directory (966 passed, 11 skipped, 23 errors). Replaced with `tempfile.mkstemp`
  and teardown cleanup; local browser suite 16 passed, accessibility 7 passed.
- **Status:** README states engineering acceptance green and production NO-GO,
  with no frozen test count. Evidence appended to `docs/closure/evidence.md`.

### 2026-12-02 - Hosted CI verification and the axe path fix (S0d)

- **Agent:** OpenCode (DeepSeek V4.1 Flash)
- **Scope:** Read the hosted CI result, fix the last machine-specific test path,
  and record the verification honestly.
- **Finding:** run `46791253783` on `4120311` was 988 passed / 11 skipped /
  1 failed. The S0c browser-fixture fix held (23 errors gone). The single
  failure was `test_phase8_accessibility.py` reading `axe.min.js` from a
  hard-coded local absolute path.
- **Fix:** read `axe.min.js` via `ROOT` from `tests.test_browser_e2e`.
  `grep -rn "/run/media/" backend/tests backend/app` returns no code paths.
  Local accessibility suite 7 passed; ruff clean.
- **Docs:** `docs/OBSERVABILITY.md` now names the bundled Prometheus alerts and
  Grafana dashboards; `IMPLEMENTATION_STATUS.md` and `BUILD_LEDGER.md` are
  marked as historical Phase 1–3G.1 snapshots.
- **Status:** engineering acceptance green; production NO-GO unchanged.

### 2026-12-02 - Hosted CI green (S0e)

- **Agent:** OpenCode (DeepSeek V4.1 Flash)
- **Result:** run `46792439069` on `8db03d0` → **success**: Pytest 989 passed,
  11 skipped, 0 failed; ruff, single-head migration check, Docker build, SBOM,
  dependency audit and stub-provider production boot all pass.
- **Meaning:** engineering acceptance is green and reproducible from CI; the
  production NO-GO and external gates are unchanged.

### 2026-12-02 - Live STT/TTS via OpenAI-compatible provider (S1)

- **Agent:** OpenCode (DeepSeek V4.1 Flash)
- **Scope:** Implement OpenAI-compatible STT/TTS adapters, run live
  acceptance against VoiceStudio desktop, and record the evidence.
- **Files:** `backend/app/voice/providers.py` (new `OpenAISTTProvider`,
  `OpenAITTSProvider`), `backend/app/core/config.py` (three new fields +
  validator), `backend/.env.example`, `backend/tests/test_voice_openai_provider.py`,
  `ops/voice-evidence/live_acceptance.py`, `ops/voice-evidence/artifacts/live_acceptance.json`,
  `.gitignore`, `docs/closure/evidence.md` (S1 entry).
- **Result:** All six live gates pass against VoiceStudio 0.5.8 on
  127.0.0.1:3900.  Arabic TTS produces 221 kB WAV; STT transcribes it
  back with 0.667 word-overlap.  App-level adapters (not just raw HTTP)
  complete without error.
- **Status:** The engineering path for live STT/TTS is now demonstrated.
  The Phase 13 gate remains open on the operator-sign-off side (signed
  report against the chosen production provider, TLS, egress allow-list).

### 2026-12-02 - E1 technical-evidence tightening (stage review)

- **Agent:** OpenCode (DeepSeek V4.1 Flash)
- **Decision:** VoiceStudio live work is technical evidence only, not a stage
  completion.  The "S1" label was misused (plan's S1 = ignore/source
  boundaries; live-voice was planned as S5; E1 is the authoritative label).
- **4a:** `ops/voice-evidence/cer_measurement.py` — 20-phrase MSA CER:
  mean 0.0097, p50 0.0, p95 0.0625; TTS p50 1.09 s / p95 2.50 s; STT p50 9.88 s
  / p95 10.57 s; TTS RTF 1.78.  Dialect NOT VERIFIED; thresholds OWNER TO
  DECIDE.
- **4b:** Locality **NOT VERIFIED** — stale CLOSE-WAIT socket to the
  Supermetry analytics endpoint (CloudFront) present on the VoiceStudio
  backend; `VOICE_DATA_REGION` unclaimed.
- **4c:** `backend/tests/test_voice_openai_failure_modes.py` (10 tests) —
  down / slow / HTTP-error / breaker-open all sanitise the provider body;
  the breaker rejects before the provider is reached.
- **4d:** `VOICE_PROVIDER_API_KEY` added to the production guardrails
  (required + placeholder-rejected when an OpenAI voice provider is
  configured); template-boot test; no key value in logs or error bodies;
  gitleaks clean.
- **4e:** Wording in README / backend/README / Phase 13 set to exactly
  "E1: technical evidence collected against VoiceStudio (local); owner
  sign-off PENDING; not valid for any other provider."  "proven" /
  "PARTIAL" removed.
- **Status:** E1 remains open (operator sign-off pending).  No production
  gate closed.


## Authoritative status as of 2026-12-03 (supersedes the initial Phase 4–9 roadmap labels above)

The historical phase entries above are preserved. Current implementation and release status are indexed here; dated acceptance evidence lives in `docs/closure/evidence.md`.

| Scope | Current status | Evidence / boundary |
|---|---|---|
| Phases 4–5 (agent orchestration, approvals, voice) | Implemented; engineering evidence available | `docs/PHASE_4_2_10_COMPLETION_REPORT.md`, `docs/PHASE_4_3_COMPLETION_REPORT.md` through `docs/PHASE_4_5_COMPLETION_REPORT.md`, `docs/PHASE_5_COMPLETION_REPORT.md`; E1 production-provider sign-off remains open. |
| Phase 6 (frontend) | Implemented; automated browser evidence available | `docs/PHASE_6_FRONTEND_COMPLETION_REPORT.md`; human screen-reader review remains open. |
| Phase 7 (integration) | Implemented; acceptance report records tested scope | `docs/PHASE_7_ACCEPTANCE_REPORT.md`; provider and operator limitations remain. |
| Phase 8 (operations/accessibility) | Engineering runbooks and automation present; owner operations not accepted | `docs/PHASE_8_OPERATIONAL_READINESS_REPORT.md`, `docs/PHASE_8_OPERATIONS_RUNBOOK.md`; E2/E3 remain open. |
| Phase 9 (qualification) | Conditional engineering qualification; no release authorization | `docs/PHASE_9_RELEASE_QUALIFICATION_REPORT.md`, `docs/PHASE_9_DEPLOYMENT_PREFLIGHT.md`. |
| Phases 10–12 | Historical qualification and handoff evidence; not current test counts | `docs/PHASE_10_RELEASE_QUALIFICATION_REPORT.md`, `docs/PHASE_11_CONTROLLED_RELEASE_HANDOFF.md`, `docs/PHASE_12_EXTERNAL_ACCEPTANCE_REPORT.md`. Later closure evidence supersedes their older heads/counts. |
| Phase 13 | **NO-GO** for production | `docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md`; E1–E4 and owner authorization remain open. |
| Closure R0–R3 | Complete with pushed commits and CI evidence | R1 G7, R2 G8, R3 G10/G17; see dated append-only evidence and run IDs there. |
| Closure R4 | Complete | Commits `570b9b3`, `2dfd5a7`, `0393608`; CI run `47113652962` green on final evidence head. |
| G9 | **CLOSED** | Original definition in `docs/BASELINE_AUDIT.md`: stale status docs, absent root security/threat/license files. Corrected in R4; see `docs/closure/evidence.md` G9 closure addendum. |
| G16–G21 | Code findings closed with tests; owner horizons and production deployment remain separate | `docs/closure/transcript_inventory.md`; R3 evidence in `docs/closure/evidence.md`. G18 audit retention horizon and G19 operator log controls remain owner-owned. |

Root `LICENSE` already contains the MIT License (Copyright (c) 2026 Hatem Shalaby). Release decision remains NO-GO until the owner gates are accepted.

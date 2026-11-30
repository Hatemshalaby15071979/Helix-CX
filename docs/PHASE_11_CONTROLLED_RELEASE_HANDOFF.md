# Phase 11 — External Acceptance Closure & Controlled Release Handoff

**Decision: CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED.**
This is an engineering handoff, **not** deployment authorization. Evidence collected 2026-11-30.

---

## A. Repository integrity

| Item | Value |
|---|---|
| Initial branch / HEAD | `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409` |
| Final branch / HEAD | `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged) |
| Initial dirty-work inventory | 117 entries (no staged files) |
| Final dirty-work inventory | 119 entries — 117 preserved + 2 new Phase 11 docs (no staged files) |
| Files changed in Phase 11 | `docs/PHASE_11_RELEASE_PACKAGE.md`, `docs/PHASE_11_CONTROLLED_RELEASE_HANDOFF.md` (both new) |
| Pre-existing work | **All 117 entries preserved**, including all Phase 9/10 changes |
| Commit / push / tag / deployment | **None** |
| `BUILD_LEDGER.md`, `IMPLEMENTATION_STATUS.md` | **Untouched** |
| Secrets / credentials | None created, exposed, or fabricated |

No source-code or test changes were needed in Phase 11; all workstreams were assessment,
verification, and handoff. The single added inventory entry is the release package document.

---

## B. Technical acceptance

| Area | Command / environment | Result |
|---|---|---|
| **PostgreSQL (full)** | `pytest -q` on isolated PG `helix_p11`, Redis, Ollama, `a1b2c3d4e5f6` | **913 passed, 1 skipped, 0 failures, 343.06s** |
| **SQLite (full)** | `pytest -q` with disposable Redis | **841 passed, 73 skipped, 0 failures, 327.29s** |
| **Redis** | `pytest tests/test_phase3f_rate_limit.py -q` (real Redis 7) | **9 passed, 0 failures, 0.89s** |
| **Browser E2E + a11y** | `pytest tests/test_browser_e2e.py tests/test_phase8_accessibility.py -q` (Chrome 158) | **23 passed, 0 failures, 127.20s** |
| **Security** | 6 security test modules, isolated PG | **78 passed, 0 failures, 9.42s** |
| **Agent 109** | `pytest tests/agents -q` | **109 passed, 8 skipped, 0 failures, 6.68s** |
| **Real provider + RLS + contamination fix** | focused run on freshly migrated PG | **16 passed, 0 failures, 5.29s** |
| **Real-provider eval** | Ollama `qwen3.5:9b-heretic` / `nomic-embed-text:latest` | 6 cases, PASS, det 1.0 / LLM 0.833 / validated 0.833, 318.6 ms |

**Phase 10 contamination fix verified:** the graph-concurrency test (`tests/agents/test_pg_checkpoint.py`)
patches `OllamaChatClient` once around the concurrent resumes; it passed within the full PostgreSQL
suite and alongside the real-provider and RLS tests (16 passed). No assertions were weakened, no
tests skipped, no blanket retries added.

Note on focused RLS tests: they require a database where Alembic migrations have been applied
(`alembic upgrade head`); the session-scoped conftest calls `Base.metadata.drop_all` at teardown,
so running them immediately after a full suite on the same DB shows missing policies/grants. This
is expected test isolation, not a defect — re-migrating yields 16 passed.

### Operational verification
- **Migration chain:** 14 revisions; fresh DB upgrade → head `a1b2c3d4e5f6`; 4 checkpoint tables;
  `tenant_isolation_resume_dispatches` policy present. Isolated downgrade/upgrade round trip of
  `a1b2c3d4e5f6` succeeded.
- **Production Compose:** `docker compose -f docker-compose.prod.yml config --quiet` valid with safe
  placeholder values only.
- **Local container build:** `docker build -q -t helix-cx:phase11-local .` → `sha256:1c8cb9c14cd...`;
  verified non-root (`appuser`, uid 1000), healthcheck on `/api/v1/health`, required assets present.
  Build evidence is **not** deployment-tested evidence; image not pushed.
- **Dependency lockfile:** `backend/uv.lock` (3116 lines, lock v1, Python >= 3.11) verified.

---

## C. External acceptance register

| Gate | Evidence | Responsible party | Status |
|---|---|---|---|
| STT provider | `DisabledSTTProvider` default; `HTTPSTTProvider` adapter exists but no endpoint/credentials; `health()` reports `healthy=False, detail='disabled'`; no real STT execution | Provider / engineering | **BLOCKED** |
| TTS provider | `DisabledTTSProvider` default; `HTTPTTSProvider` adapter exists but no endpoint/credentials; same health result; no real TTS execution | Provider / engineering | **BLOCKED** |
| Human screen-reader testing | axe + keyboard + CDP AX tree + Orca-registered AT-SPI tree (login page) only; speech-dispatcher not running; no spoken output captured; 18-workflow manual checklist in `docs/PHASE_9_SCREEN_READER_CHECKLIST.md` | Accessibility reviewer | **PARTIAL — NOT RUN** |
| Production provisioning | Compose template validated with placeholders; no real DB/Redis/secrets/TLS proxy provisioned | Infrastructure / operator | **PENDING** |
| Backup/restore validation | Procedures documented; isolated round trips only; no production restore rehearsal | Infrastructure / operator | **PENDING** |
| Deployment authorization | Explicitly out of scope for engineering phases | Project owner / operator | **PENDING** |

### Speech capability matrix (Workstream A)
| Capability | Implementation | Configuration | Live test | Status |
|---|---|---|---|---|
| STT | `STTProvider` protocol + `DisabledSTTProvider` + `HTTPSTTProvider` (fail-closed) | `VOICE_STT_PROVIDER=disabled` by default; URL/model/region/policy required | None — no endpoint or credentials | **BLOCKED** |
| TTS | `TTSProvider` protocol + `DisabledTTSProvider` + `HTTPTTSProvider` (fail-closed) | `VOICE_TTS_PROVIDER=disabled` by default; URL/model/voice/region/policy required | None — no endpoint or credentials | **BLOCKED** |
| Arabic recognition | Depends on external STT model; no local model installed (whisper/faster-whisper absent) | Requires configured STT provider/model | None | **BLOCKED** |
| Arabic speech output | Depends on external TTS model; `piper` binary present but no Arabic voice/model configured or wired to adapter | Requires configured TTS provider/voice | None | **BLOCKED** |
| Provider failure handling | Disabled adapters fail closed; HTTP adapters classify malformed JSON / upstream errors with sanitized messages (real test `test_phase10_provider.py` covers chat + voice fault paths via local stub) | N/A | Local-stub fault paths only | **PASS (stub) / BLOCKED (live)** |

**Operator procedure to unblock (no new vendor introduced):** configure `VOICE_ENABLED=true`,
set `VOICE_STT_PROVIDER=http` / `VOICE_TTS_PROVIDER=http` with `VOICE_STT_URL` / `VOICE_TTS_URL`,
`VOICE_STT_MODEL` / `VOICE_TTS_MODEL`, `VOICE_TTS_VOICE`, `VOICE_DATA_REGION`,
`VOICE_PROVIDER_RETENTION_POLICY`, and provider credentials in the secret manager; then run a
real Arabic audio fixture through the voice WebSocket workflow and record timeouts, error
classification, redaction, and recovery. Until then, STT/TTS remain BLOCKED and no speech quality
is claimed. Mocks/local stubs are explicitly distinguished from real Ollama calls.

---

## D. Deployment preflight checklist

| # | Prerequisite | Verification command / procedure | Expected result | Evidence location | Actual status |
|---|---|---|---|---|---|
| 1 | Repo integrity | `git rev-parse HEAD` / `git status --short` | HEAD `e202e75…`, 119 dirty, no staged | §A | **PASS** |
| 2 | Python deps / lockfile | `uv sync --locked` or `pip install -e .` from `pyproject.toml` | Install succeeds | `backend/uv.lock` | **PASS** (local venv/build) |
| 3 | Fresh migration | `DATABASE_URL=<admin-url> alembic upgrade head` | Head `a1b2c3d4e5f6`, 4 checkpoint tables, RLS policy | §B; `tests/test_phase10_rls.py` | **PASS** (isolated PG) |
| 4 | Runtime role permissions | Role is NOSUPERUSER/NOBYPASSRLS; grants from `a1b2c3d4e5f6` present | Cross-tenant read/update/delete blocked; missing context fails closed | `tests/test_phase10_rls.py` | **PASS** (real PG) |
| 5 | Redis auth + failure policy | Configure `REDIS_URL`; check `/health/redis` | Connected healthy; fail-closed on outage | `tests/test_phase3f_rate_limit.py` | **PASS** (test Redis); **PENDING** (prod) |
| 6 | Secrets provisioned | Load `SECRET_KEY`, `TENANT_CONTEXT_HMAC_SECRET`, `THROTTLE_ACCOUNT_KEY_SECRET`, DB/Redis creds from secret manager | Non-placeholder, rotated, not in repo | `docs/PHASE_11_RELEASE_PACKAGE.md` §2 | **PENDING** |
| 7 | Compose config | `docker compose -f docker-compose.prod.yml config --quiet` | Valid | §B | **PASS** (placeholders) |
| 8 | TLS + reverse proxy | Terminate TLS at proxy; set `TRUSTED_PROXY_IPS`; forward WS Upgrade + Origin | HTTPS 200; WS handshake works; `/metrics` auth enforced | `docs/PHASE_8_OPERATIONS_RUNBOOK.md` | **PENDING** |
| 9 | CORS / CSP / cookies | `BACKEND_CORS_ORIGINS`, `CSP_NONCE_ENABLED=true`, secure cookies | No wildcard origins; CSP enforced; cookies Secure+HttpOnly | security suite (78 passed) | **PASS** (config) / **PENDING** (prod) |
| 10 | Health endpoints | `GET /api/v1/health`, `/health/database`, `/health/redis` | 200 / correct component status, no detail leakage | regression suites | **PASS** (isolated) / **PENDING** (prod) |
| 11 | Backup + restore rehearsal | Encrypt backup, restore to isolated target, verify head + RLS | Restored DB passes migration/policy checks | `docs/PHASE_8_OPERATIONS_RUNBOOK.md` | **PENDING** |
| 12 | Speech providers | Real Arabic STT/TTS fixture through voice workflow | Transcript + synthesized audio, redaction, recovery | §C | **BLOCKED** |
| 13 | Human screen reader | Trained SR user completes 18-workflow checklist | Defects logged and retested | `docs/PHASE_9_SCREEN_READER_CHECKLIST.md` | **PARTIAL — NOT RUN** |
| 14 | Monitoring / alerts | Import Grafana dashboards + alert rules; verify metrics auth | Dashboards populate; alerts route | `backend/ops/monitoring/` | **PASS** (artifacts) / **PENDING** (prod) |
| 15 | Deployment authorization | Project owner sign-off after gates 6, 8, 11, 12, 13 close | Written authorization | — | **PENDING** |

---

## E. Risk register

| Severity | Risk | Business impact | Technical impact | Owner | Required action | Closure evidence |
|---|---|---|---|---|---|---|
| High | No real STT/TTS provider | Arabic voice channel cannot be accepted or operated | Voice endpoints remain disabled/fail-closed | Provider / engineering | Configure endpoints, credentials, data-handling policy; run real Arabic eval | Recorded live-provider report + redaction/recovery tests |
| High | Production secrets/roles/TLS not provisioned | Cannot go live safely | Config guardrails will block startup | Infrastructure / operator | Provision secret manager, DB roles, TLS proxy, trusted IPs | Completed preflight checklist #6, #8 |
| High | Human screen-reader validation absent | Accessibility claim cannot be fully accepted | Spoken-output/human usability unknown | Accessibility reviewer | Complete 18-workflow checklist with named tester | Signed checklist + defect retest log |
| Medium | Backup/restore not rehearsed in production topology | Recovery objective unverified | Restore path may miss RLS/policies | Infrastructure / operator | Rehearse encrypted restore in isolated target | Restore verification report |
| Medium | 6-case intent evaluation is narrow | Overstates model-quality acceptance | Deterministic 1.0 / LLM 0.833 on 6 cases only | Engineering | Expand labelled Arabic corpus | New evaluation artifact |
| Low | Local image not deployment-tested | Build success mistaken for runtime readiness | Unknown prod runtime behavior | Operator | Deploy to staging and verify health + workflows | Staging verification record |
| Low | AT-SPI evidence covers login page only | Other workflows lack assistive-tree evidence | Dynamic/modals/voice tree unverified | Accessibility reviewer | Extend AT-SPI inspection during human session | Updated `PHASE_10_ACCESSIBILITY_ACCEPTANCE.md` |

---

## F. Final qualification decision

**CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED.**

Rationale:
- Engineering acceptance is strong and current: full PostgreSQL regression **913 passed / 1 skipped /
  0 failures**, SQLite **841 passed / 73 skipped / 0 failures**, plus browser, security (78), Redis,
  agent (109), and real-provider suites all green. The Phase 10 test-order contamination fix remains
  valid.
- Fresh migration and isolated rollback/upgrade evidence confirm the RLS-protected migration chain
  at head `a1b2c3d4e5f6`, with real-PG cross-tenant attack tests.
- The remaining gates are **external and organizational**: live speech providers, human
  screen-reader validation, production secret/infrastructure provisioning, backup/restore rehearsal,
  and explicit deployment authorization.
- Per the mandate, deployment authorization is **never inferred from technical test results**. No
  deployment, push, tag, or commit occurred.

**Closure path:** close the six gates in §C (in the order 6/8 → 11 → 12 → 13 → authorization), then
re-run the preflight table and upgrade this decision to `QUALIFIED FOR CONTROLLED DEPLOYMENT
AUTHORIZATION` only with the project owner's written sign-off.

### Supporting documents
- `docs/PHASE_11_RELEASE_PACKAGE.md` — reproducible release package (versions, 80-variable
  inventory, build/compose/migration/Redis/TLS/health/backup/logging/security/rollback).
- `docs/PHASE_10_RELEASE_QUALIFICATION_REPORT.md` — prior qualification baseline.
- `docs/PHASE_10_ACCESSIBILITY_ACCEPTANCE.md` — strongest truthful accessibility evidence.
- `docs/PHASE_8_OPERATIONS_RUNBOOK.md` — operator procedures.
- `backend/evaluation/real_provider/phase10_real_provider_report.json` — real-provider artifact.

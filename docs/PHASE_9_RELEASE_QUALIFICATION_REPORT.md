# Phase 9 — External Acceptance Closure & Release Qualification Report

## A. Repository integrity
- Initial branch/HEAD: `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409`.
- Initial dirty-work inventory: 103 entries (all pre-existing Phase 0–8 work).
- Final branch/HEAD: `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged).
- Final dirty-work inventory: 110 entries; all pre-existing work preserved.
- Phase 9 modifications:
  - Created: `backend/alembic/versions/f2a3b4c5d6e7_p9_outbox_rls.py`,
    `backend/evaluation/real_provider/{runner.py,real_provider_report.json}`,
    `backend/evaluation/a11y/{atspi_evidence.json,atspi_workflow_evidence.json}`,
    `backend/tests/test_phase9_real_provider.py`, `test_phase9_infra.py`,
    `docs/PHASE_9_SCREEN_READER_CHECKLIST.md`, `docs/PHASE_9_DEPLOYMENT_PREFLIGHT.md`, this report.
  - Modified: `backend/tests/test_phase8_provider_readiness.py` (environment-agnostic
    secret-leak assertion), `docs/PHASE_8_OPERATIONS_RUNBOOK.md` (new migration head +
    dispatcher RLS requirement).
- No commits, pushes, tags, or deployments. `BUILD_LEDGER.md` and
  `IMPLEMENTATION_STATUS.md` untouched.

## B. External acceptance

### Real-provider acceptance — PARTIAL (was BLOCKED)
- Started the **existing local Ollama service** (no credentials invented, no new vendor).
- Confirmed configured models are actually present: `nomic-embed-text:latest`,
  `qwen3.5:9b-heretic`; `provider_report().real_provider_evaluation_available = true`.
- Real provider calls executed (no mocked responses):
  - embedding: 768-dim vectors, correct model name.
  - chat: real Arabic generation; warm latency ~4 s (first cold load ~109 s).
  - intent classification on 6-corpus subset: deterministic 1.0, **LLM-proposed 0.8333**,
    server-validated 0.8333; mean 296 ms, 22 completion tokens.
  - artifact: `backend/evaluation/real_provider/real_provider_report.json`.
- Focused real-provider suite: **6 passed**.
- **Order-dependent defect:** in the full suite, 2 real-provider tests failed
  (observed mocked-looking `'تم'` response and a failure-path test not raising),
  although they pass in focused runs and with `tests/agents`. This is a test-isolation
  defect, not evidence of provider success; it is recorded as a defect.
- STT/TTS providers remain externally blocked; no voice-provider acceptance claimed.

### Accessibility — PARTIAL (stronger evidence, no human SR session)
- Genuine AT-SPI session established: Orca 50.3 registered on the AT-SPI desktop;
  Chrome 158 with `--force-renderer-accessibility` exposed an accessible tree.
- Verified login-page accessible objects: `document web`, `heading` (تسجيل الدخول),
  labelled entries (البريد الإلكتروني, المؤسسة), `password text` (كلمة المرور),
  `button` (دخول), `landmark`, `form`, `notification`.
- Evidence: `backend/evaluation/a11y/atspi_evidence.json`,
  `atspi_workflow_evidence.json`.
- Limitation: Orca speech output was not captured; AT-SPI interaction API could not
  drive login in the available gi bindings; no human assistive-technology user session.
- Reproducible manual checklist: `docs/PHASE_9_SCREEN_READER_CHECKLIST.md`.
- Automated axe + keyboard evidence from Phase 8 revalidated (23 browser tests passed).
- Status stays PARTIAL — no screen-reader acceptance claimed.

### Production-like infrastructure — PARTIAL / PASS for tested areas
- Isolated PostgreSQL with full migration chain; head verified `f2a3b4c5d6e7`.
- **Defect found and fixed:** `resume_dispatches` had no RLS; added migration
  `f2a3b4c5d6e7` enabling/forcing RLS + tenant policy. Runbook updated with dispatcher
  role/tenant-context requirement.
- Real PostgreSQL qualification tests passed: migration/RLS/verifier ownership,
  transaction+reconnect, health endpoints (no secret leakage), ticket lifecycle/replay.
- Real Redis container: connectivity, failure classification, recovery checks PASS.
- No cloud/paid infrastructure created. Production environment itself remains PENDING.

## C. Test execution record
| Command | Environment | Result |
|---|---|---|
| `pytest tests/agents -q` | local venv | **109 passed, 8 skipped, 178 warnings, 5.98s** |
| `pytest tests/test_phase9_real_provider.py tests/test_phase9_infra.py -q` | Ollama + isolated PG + Redis | **11 passed, 18 warnings, 114.26s** |
| `pytest -q` (full SQLite) | venv, disposable Redis | **836 passed, 71 skipped, 212 warnings, 245.36s** |
| `pytest tests/test_browser_e2e.py tests/test_phase8_accessibility.py -q` | real Chrome + uvicorn | **23 passed, 17 warnings, 129.13s** |
| `pytest tests/test_phase3f_rate_limit.py -q` | disposable Redis | **9 passed, 17 warnings** |
| `pytest -q` (full PostgreSQL, fresh DB) | isolated PG + Redis + Ollama | **904 passed, 2 failed, 1 skipped, 265 warnings, 272.85s** |
| Real-provider evaluation runner | Ollama `qwen3.5:9b-heretic` | 6 cases, status PASS, accuracy deterministic 1.0 / LLM 0.8333 / validated 0.8333 |

The 2 full-suite failures are the order-dependent real-provider tests described above;
all other 904 executed tests passed. No test was counted as passed without execution.

## D. Release qualification matrix
| Acceptance area | Status |
|---|---|
| Codebase integration | PASS |
| Browser UX | PASS |
| Security | PASS |
| Automated accessibility | PASS |
| Screen-reader accessibility | PARTIAL |
| Real-provider integration | PARTIAL (LLM/embeddings PASS focused; STT/TTS BLOCKED; full-suite flaky) |
| PostgreSQL operational qualification | PARTIAL (isolated PG PASS; production environment PENDING) |
| Redis operational qualification | PARTIAL (real local Redis PASS; production PENDING) |
| Production configuration | PARTIAL (guardrails PASS; operator secrets not provisioned) |
| Deployment preflight | PARTIAL (procedure validated; operator actions outstanding) |
| Actual deployment | PENDING |

## E. Outstanding blockers
| Severity | Blocker | Evidence | Prerequisite | Owner | Closure action |
|---|---|---|---|---|---|
| High | STT/TTS real providers unavailable | provider check / voice disabled | Credentials + endpoints + data policy | provider/operator | Configure and run real speech eval |
| High | Production secrets/roles not provisioned | preflight checklist | Secret manager + DB provisioning | operator/security | Provision and verify |
| Medium | No human screen-reader session | AT-SPI evidence, checklist | Trained SR user + desktop session | engineering/a11y | Complete manual checklist |
| Medium | Provider tests order-dependent in full suite | 2 failures in full PG run | Isolate provider test state | engineering | Fix test isolation |
| Medium | Real proxy/TLS not deployed | runbook review | Infrastructure | operator | Deploy and verify WS/TLS |
| Low | Backup/restore rehearsal not executed | preflight PARTIAL | Isolated restore target | operator | Rehearse |

## F. Final decision
**CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED.**

Rationale: codebase, browser, security and automated accessibility evidence is strong;
the real Ollama provider was genuinely exercised for embeddings/chat/intent routing;
infrastructure qualification passed on isolated real services; a material RLS defect
was found and fixed. However, STT/TTS providers remain blocked, screen-reader
acceptance has no human session, production provisioning/deployment is pending, and
two real-provider tests are order-dependent in the full suite. This is an engineering
qualification assessment, not permission to deploy.

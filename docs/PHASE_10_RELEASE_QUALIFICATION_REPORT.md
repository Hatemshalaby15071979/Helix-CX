# Phase 10 — Acceptance Closure, Regression Stabilization & Final Release Qualification

## A. Repository preservation
- Initial branch/HEAD: `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409`.
- Initial dirty-work inventory: 111 entries (103 pre-existing + 8 Phase 9).
- Final branch/HEAD: `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged).
- Final dirty-work inventory: 116 entries; **all pre-existing and Phase 9 work preserved**.
- Phase 10 changes:
  - Created: `backend/alembic/versions/a1b2c3d4e5f6_p10_dispatch_rls_grants.py`,
    `backend/tests/test_phase10_rls.py`, `test_phase10_provider.py`,
    `backend/evaluation/real_provider/phase10_real_provider_report.json`,
    `docs/PHASE_10_ACCESSIBILITY_ACCEPTANCE.md`, this report.
  - Modified: `tests/agents/test_pg_checkpoint.py` (concurrent-patch fix + regression guard),
    `tests/test_phase9_infra.py` / `tests/test_phase10_rls.py` (current head assertions),
    `tests/test_phase8_provider_readiness.py` (environment-agnostic secret assertion),
    `app/services/chat.py` (error sanitization fix),
    `docs/PHASE_8_OPERATIONS_RUNBOOK.md` (grants/head update).
- No commit, push, tag, or deployment. `BUILD_LEDGER.md` and `IMPLEMENTATION_STATUS.md` untouched.

## B. PostgreSQL regression — original failures resolved
- **Symptoms:** two real-provider tests passed alone but failed in the full suite
  (`'تم'` mock response; failure-path test not raising).
- **Root cause identified:** `tests/agents/test_pg_checkpoint.py` patched
  `app.services.chat.OllamaChatClient` *inside each of two concurrent coroutines*
  (`asyncio.gather`). Overlapping `patch.object.__exit__` calls restored a stale
  MagicMock into the shared module global, contaminating later real-provider tests.
- **Corrective change:** patch once around the `gather`; added a regression guard
  asserting `chat_module.OllamaChatClient` is still a class after the scenario.
- **Verification:** focused tests pass; both together pass; **full PostgreSQL suite:
  913 passed, 1 skipped, 0 failures**.
- No assertions were weakened, no tests skipped, no blanket retries added for this defect.

## C. Provider acceptance
| Capability | Result | Evidence |
|---|---|---|
| Real embedding calls | PASS | 768-dim, correct model, empty + concurrent requests (`test_phase10_provider.py`) |
| Real Arabic chat | PASS | real `qwen3.5:9b-heretic` generation |
| Intent evaluation | PARTIAL | 6-case real evaluation: deterministic 1.0, LLM 0.833, validated 0.833; artifact `phase10_real_provider_report.json`; too small for broad model-quality claims |
| Provider failure handling | PASS | timeout, invalid model, connection loss, malformed JSON, upstream 503 — stable codes, no URL/secret leakage (chat adapter leak fixed) |
| Real STT | BLOCKED | no configured speech provider/credentials; default adapters fail closed |
| Real TTS | BLOCKED | same |

Mocks/local stubs are explicitly distinguished from real Ollama calls; no real speech
quality is claimed.

## D. Accessibility
| Validation | Result |
|---|---|
| Automated accessibility (axe) | PASS |
| Browser keyboard testing | PASS |
| Accessibility tree (CDP) | PASS |
| AT-SPI (Orca registered + Chrome tree) | PASS for login page |
| Actual Orca speech output | NOT RUN (speech-dispatcher not running; no spoken capture) |
| Human screen-reader review | NOT RUN (PARTIAL overall; 18-workflow checklist provided) |

Details and fixed defects: `docs/PHASE_10_ACCESSIBILITY_ACCEPTANCE.md`.

## E. Security and infrastructure
- **RLS migration verified:** chain head `a1b2c3d4e5f6`; migration Phase 9 added RLS to
  `resume_dispatches`; Phase 10 added runtime DML/schema/function grants. Real-PG tests
  prove tenant B cannot read/update/delete tenant A's dispatch, missing context fails
  closed, and tenant A can read its own row. Dispatcher role/tenant-context requirement
  documented in the runbook.
- Redis (real container): connectivity, failure classification, recovery PASS.
- Tenant isolation, HMAC, voice tickets, WS Origin/replay, CSRF/XSS, production config
  guardrails: all PASS in regression suites.
- Operational readiness: runbook + preflight validated as far as the environment permits;
  actual production provisioning/deployment remains PENDING.

## F. Test execution record
| Command | Environment | Result |
|---|---|---|
| `pytest tests/agents -q` | venv | **109 passed, 8 skipped, 178 warnings, 6.30s** |
| `pytest -q` (SQLite) | venv + disposable Redis | **841 passed, 73 skipped, 212 warnings, 315.35s** |
| `pytest tests/test_browser_e2e.py tests/test_phase8_accessibility.py -q` | real Chrome + uvicorn | **23 passed, 17 warnings, 128.53s** |
| `pytest tests/test_phase3f_rate_limit.py -q` | disposable Redis | **9 passed, 17 warnings** |
| `pytest -q` (PostgreSQL) | isolated PG head `a1b2c3d4e5f6`, Redis, Ollama | **913 passed, 1 skipped, 265 warnings, 278.45s** |
| Real-provider evaluation | Ollama `qwen3.5:9b-heretic` | 6 cases, status PASS, latency 318.6 ms (Phase 10 artifact) |

## G. Outstanding risks
| Severity | Blocker | Evidence | Prerequisite | Owner | Action |
|---|---|---|---|---|---|
| High | Real STT/TTS provider unavailable | provider report; voice disabled | Credentials + endpoint + data policy | provider/operator | Configure and run speech eval |
| High | Production secrets/roles not provisioned | preflight | Secret manager + DB provisioning | operator/security | Provision and verify |
| Medium | Human screen-reader session absent | AT-SPI evidence + checklist | Trained SR user | engineering/a11y | Complete 18-workflow checklist |
| Medium | Real proxy/TLS not deployed | runbook | Infrastructure | operator | Deploy and verify |
| Low | Backup/restore rehearsal not executed | preflight | Isolated restore target | operator | Rehearse |
| Low | 6-case intent evaluation is narrow | provider artifact | Larger labelled corpus | engineering | Expand corpus |

## H. Final decision
**CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED.**

The two PostgreSQL full-suite failures were resolved with an identified root cause and
regression guard; the complete PostgreSQL suite now passes with zero failures. Real
Ollama integration is current and current-failure handling is hardened. The RLS migration
is verified on real PostgreSQL with explicit cross-tenant attack evidence. Remaining
blockers are external (speech providers, production provisioning, human screen-reader
review, deployment), so a fully qualified production release is not claimed. This is an
engineering qualification decision, not authorization to deploy.

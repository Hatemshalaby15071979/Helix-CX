# Phase 4.2.6 Final Acceptance Report — Trusted Tenant Identity Architecture & Final Acceptance

## 1. Starting Git Baseline
- Branch: `main`
- HEAD: `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged)
- No commit, push, deploy, reset, clean, stash, or overwrite of user changes.
- `BUILD_LEDGER.md` and `IMPLEMENTATION_STATUS.md` untouched.

## 2. Initial Working Tree Status
Pre-existing dirty/untracked files preserved (see Final Git Status). All prior Phase 4.2 artifacts retained.

## 3. Tenant Identity Architecture Decision
Delivered `docs/PHASE_4_2_TENANT_IDENTITY_ADR.md`.

**Verified finding (not obscured):** both business tables (`tenant_id = app.current_tenant_id()` reading `app.tenant_id`) and checkpoint tables (`current_setting('app.current_tenant_id')`) rely on **mutable custom GUCs**. The non-superuser runtime role can `set_config()` another tenant's identity and access that tenant's rows. `test_pg_checkpoint_rls_guc_spoofable_by_same_role` PASS confirms this on real PG.

**Decision:** near-term boundary = HMAC-authenticated tenant context verified by a `SECURITY DEFINER` function (Option 4); strategic target = tenant-specific DB identities or a trusted DB broker.

**Empirical proof in isolated DB (`helix_adr_test`, dropped after):** all six checks passed —
- legacy raw-GUC design spoofable (confirmed),
- secure design blocks victim-id spoofing and token/id mismatch,
- legitimate token sees only own tenant,
- runtime role cannot read the secret table,
- runtime role cannot replace the definer function.

**Rollout status: BLOCKED.** The secure boundary is proven but **not deployed**. Production remains on the spoofable design until the coordinated app+DB migration in the ADR is completed.

## 4. Runtime Database Role Validation
- Main SQLAlchemy engine: production startup validation added (`rolsuper/rolbypassrls` check in `app/main.py`).
- Checkpoint pool: `create_checkpoint_manager(strict_runtime_role=settings.is_production)`.
- `helix_runtime` (NOLOGIN) and `helix_runtime_test` (LOGIN) are NOSUPERUSER/NOBYPASSRLS; dev `postgres` superuser bypasses RLS.
- **Incomplete**: migration/admin/runtime/checkpoint credential separation, full ownership/privilege/SET ROLE startup assertions.

## 5. RLS Security Results (real PG)
| Check | Result |
|---|---:|
| RLS + FORCE RLS on 13 tables (business + checkpoint) | PASS |
| Runtime role cross-tenant SELECT/UPDATE/DELETE (checkpoints/writes/blobs) blocked | PASS |
| Missing tenant context fails closed | PASS |
| Saver runtime role with other-tenant GUC cannot read tenant A tuple | PASS |
| Connection reuse tenant-context safety | PASS |
| Same-role GUC spoofing (critical finding) | CONFIRMED VULNERABLE |
| HMAC-verified definer function blocks spoofing (isolated DB) | PASS (proven, not deployed) |

## 6. Approval Database Binding
- **NOT IMPLEMENTED.** `Approval` model has no DB-enforced conversation/execution relationship. API checks tenant ownership and graph revalidates fingerprint, but cross-conversation/cross-execution approval substitution is not DB-prevented.

## 7. Authenticated API Test Results
- Routes exist (`POST /api/v1/agents/runs`, `GET .../runs/{conversation_id}/{turn_index}`, `POST .../resume`) with `Principal` auth, tenant from token, conversation/approval tenant checks, caller config stripping, decision persisted before resume.
- **NOT RUN**: actual HTTP integration tests for unauth/forged identity/cross-tenant/status exposure/approval tamper/resume/restart-between-commit-and-resume. No durable resume-dispatch/outbox implemented.

## 8. Graph-Level Concurrency Evidence
- **PASS (service-level, real PG)**: `test_pg_concurrent_approved_execution_single_business_action` — 1 success, 1 `ApprovalAlreadyExecutedError`, 1 completed interaction.
- **NOT RUN**: two LangGraph instances resuming same execution, concurrent authenticated resume requests, duplicate interrupt resume commands.

## 9. Failure-Injection Results
- **PASS**: restart-before-execution with new checkpointer instance; pending approval survives; approved op executes once.
- **NOT RUN**: termination after approval commit before resume, restart during execution, DB disconnect during execution, ambiguous-outcome retry, expiry during interruption, external outbox.

## 10. Citation and Answerability Results
- **NOT EXECUTED.** No P4.2.6-F matrix run. Existing services unchanged.

## 11. Leakage Test Results
- **SMOKE ONLY**: `test_tool_error_sanitization_does_not_leak_secret_marker` PASS. Full synthetic secret-marker matrix not executed.

## 12. PostgreSQL Regression
- **NOT RUN** (full backend suite). No destructive full-suite migration against shared dev DB. Isolated DBs used only for the ADR proof and were dropped. Agent PG checkpoint tests PASS.

## 13. SQLite Regression
- `cd backend && .venv/bin/python -m pytest -q` with isolated Redis available → **642 passed, 50 skipped, 178 warnings in 87.00s (0:01:26)**.

## 14. Redis Test Results
- Disposable `redis:7-alpine` on `127.0.0.1:6380` (started/stopped). `pytest tests/test_phase3f_rate_limit.py -q` → **9 passed, 17 warnings in 0.82s**.

## 15. Files Changed
### Created this phase
- `docs/PHASE_4_2_TENANT_IDENTITY_ADR.md`
- `docs/PHASE_4_2_6_FINAL_ACCEPTANCE_REPORT.md`

### Modified (prior phases, retained)
- `backend/app/main.py`, `backend/app/agents/checkpointer.py`, `backend/app/api/__init__.py`
- `backend/tests/agents/test_pg_checkpoint.py`, `backend/tests/agents/test_security_matrix.py`
- `backend/app/api/agents.py`

### Preserved pre-existing user changes
- `BUILD_LEDGER.md`, `IMPLEMENTATION_STATUS.md`, `backend/app/services/answerability.py`, `backend/app/services/bilingual.py`, `backend/app/services/retrieval.py`, `backend/evaluation/security/real_model/runner.py`, `backend/tests/test_tenant_context.py`, `backend/evaluation/security/real_model/benign_cross_lingual.jsonl`, `docs/PHASE_4_AGENT_ARCHITECTURE.md`, all prior Phase 4.2 reports.

## 16. Remaining Production Risks
1. **Critical, unresolved:** deployed tenant identity relies on spoofable mutable GUCs for business and checkpoint data; the proven HMAC boundary is not deployed.
2. Migration/admin/runtime/checkpoint credential separation and full startup privilege assertions incomplete.
3. Approval not DB-bound to conversation/execution.
4. No authenticated HTTP E2E tests; no durable resume-dispatch for commit-before-resume failure.
5. No graph-level concurrent resume or fault-injection evidence.
6. Citation/answerability matrix not run; leakage matrix smoke-only.
7. Full PostgreSQL regression not run in an isolated disposable DB.

## 17. Phase 4.2 Acceptance Decision
**PHASE 4.2 IS NOT ACCEPTED / NOT CLOSED.**

The critical tenant identity vulnerability remains unresolved **in the deployed path**:
arbitrary SQL under the shared runtime role can change tenant context and access another tenant's records. A defensible boundary (HMAC-verified context) has been designed and **proven in an isolated DB**, but it is not deployed. Combined with the remaining blockers (DB privilege separation, approval binding, authenticated API E2E, graph-level concurrency/fault injection, citation/leakage matrices, full PG regression), closure would be unsupported by evidence.

## 18. Final Git Status
- ` M BUILD_LEDGER.md`
- ` M IMPLEMENTATION_STATUS.md`
- ` M backend/app/api/__init__.py`
- ` M backend/app/main.py`
- ` M backend/app/services/answerability.py`
- ` M backend/app/services/bilingual.py`
- ` M backend/app/services/retrieval.py`
- ` M backend/evaluation/security/real_model/runner.py`
- ` M backend/tests/test_tenant_context.py`
- `?? backend/app/agents/`
- `?? backend/app/api/agents.py`
- `?? backend/evaluation/security/real_model/benign_cross_lingual.jsonl`
- `?? backend/tests/agents/`
- `?? docs/PHASE_4_2_1_REMEDIATION_REPORT.md`
- `?? docs/PHASE_4_2_2_COMPLETION_REPORT.md`
- `?? docs/PHASE_4_2_2_FINAL_CLOSURE_REPORT.md`
- `?? docs/PHASE_4_2_3_COMPLETION_REPORT.md`
- `?? docs/PHASE_4_2_3_FINAL_ACCEPTANCE_REPORT.md`
- `?? docs/PHASE_4_2_4_ACCEPTANCE_REPORT.md`
- `?? docs/PHASE_4_2_5_FINAL_ACCEPTANCE_REPORT.md`
- `?? docs/PHASE_4_2_TENANT_IDENTITY_ADR.md`
- `?? docs/PHASE_4_2_6_FINAL_ACCEPTANCE_REPORT.md`
- `?? docs/PHASE_4_AGENT_ARCHITECTURE.md`

## Phase 4.2 Acceptance Gates
- [ ] A defensible tenant identity architecture is implemented. *(ADR delivered + boundary proven in isolated DB; NOT deployed)*
- [ ] Runtime database credentials are non-superuser and NOBYPASSRLS. *(startup validation wired; separation incomplete)*
- [ ] Migration privileges are separated. *(not done)*
- [ ] Protected checkpoint and business data are isolated. *(app-layer + spoofable GUC RLS; critical gap open)*
- [ ] Approval is database-bound to conversation and execution. *(not done)*
- [ ] Authenticated HTTP invocation works. *(route exists; E2E not tested)*
- [ ] Authenticated approval works. *(not E2E tested)*
- [ ] Authenticated graph resume works. *(not E2E tested)*
- [ ] Approval persistence precedes resume. *(code path; not fault-injection proven)*
- [ ] Duplicate concurrent resumes cannot duplicate business execution. *(service-level PASS; graph-level not proven)*
- [ ] Restart and ambiguous-outcome recovery pass. *(restart-before-execution PASS; ambiguous not proven)*
- [ ] Citation and answerability matrix passes. *(not run)*
- [ ] Leakage matrix passes. *(smoke only)*
- [ ] Full PostgreSQL regression passes. *(not run)*
- [ ] Full SQLite regression passes where supported. **(642 passed, 50 skipped, 178 warnings with isolated Redis)**
- [x] User modifications preserved.
- [x] Final documentation is complete.

## Actual Commands / Results
- `cd backend && .venv/bin/python -m pytest tests/agents -q` → **24 passed, 178 warnings, 12.04s**
- `cd backend && .venv/bin/python -m pytest -q` (isolated Redis available) → **642 passed, 50 skipped, 178 warnings, 87.00s**
- `pytest tests/test_phase3f_rate_limit.py -q` (isolated Redis) → **9 passed, 17 warnings, 0.82s**
- Isolated-DB HMAC boundary proof → **6/6 checks passed** (legacy spoofable confirmed; secure boundary effective)

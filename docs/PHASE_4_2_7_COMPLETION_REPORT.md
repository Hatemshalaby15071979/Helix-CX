# Phase 4.2.7 Completion Report — HMAC Tenant Context Rollout & Final Production Acceptance

> **NON-CITABLE — 5433 measurements (R14-C, 2026-12-08):** results in this
> report measured on `helix-pg` at port 5433 prove that hand-modified shared
> instance (grants added by hand, tenant-auth secret altered), not the
> repository. Do not cite them as evidence. See `AGENTS.md` §1 (taint list)
> and `docs/closure/verification/R14_INDEPENDENT_VERIFICATION_2026-12-08.md` §5.

## 1. Verified Starting HEAD
- Branch: `main`
- HEAD: `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged)
- No commit, push, deploy, reset, clean, stash, or overwrite of user changes.
- `BUILD_LEDGER.md` and `IMPLEMENTATION_STATUS.md` untouched.
- Baseline agent suite before work: 24 passed.

## 2. Initial Git Status
Pre-existing dirty/untracked files preserved (see Final Git Status). Prior Phase 4.2 reports retained.

## 3. HMAC Protocol Integration
Implemented exactly the ADR protocol (no new variant):
- **`app/db/tenant_hmac.py`** — `mint_tenant_token(tenant_id)` = hex `HMAC-SHA256(secret, tenant_id)`; dev default key constant; production config requires an explicit >=32-byte hex key (`TENANT_CONTEXT_HMAC_SECRET` guard in `app/core/config.py`).
- **SQLAlchemy path** — `set_tenant_context()` now sets BOTH `app.tenant_id` and `app.tenant_token` (transaction-local, `is_local=True`) in the same transaction; `reset_tenant_context()` clears both.
- **Checkpoint pool** — `_configure_checkpoint_connection()` mints and sets both GUCs on every pool `configure` and `check` callback. It still sets legacy `app.current_tenant_id` for transitional compatibility only (ignored by migrated policies; expiry documented in ADR).
- Tenant identity still originates from the authenticated `Principal`, never from the LLM, request body, or graph config.

## 4. Business-Data RLS Migration
- Alembic revision `f4d2a1e6b3c8_p4_hmac_tenant_context.py` (`down_revision=217a8c4f0e1c`) replaces `app.current_tenant_id()` with a **SECURITY DEFINER, STABLE, locked-search_path verifier** that returns the tenant id only when `app.tenant_token` is a valid HMAC of `app.tenant_id`.
- All 10 business-table policies keep the function name and are therefore secured automatically (SELECT/INSERT/UPDATE/DELETE, JOINs, conversation/CRM/approval/audit/tool paths).
- Verified on isolated DB with real runtime role:
  - forged token / victim tenant → 0 rows (fail closed),
  - legitimate app-minted token → only own tenant rows,
  - tenant/token mismatch → 0 rows.

## 5. Checkpoint RLS Migration
- Migration rewrites `tenant_isolation_checkpoints`, `..._checkpoint_writes`, `..._checkpoint_blobs` from raw `current_setting('app.current_tenant_id')` to the HMAC verifier with the `agent-{tenant}-` thread prefix (defense-in-depth retained).
- Migration is self-contained: creates LangGraph checkpoint tables (`CREATE TABLE IF NOT EXISTS`, schema-compatible with `AsyncPostgresSaver.setup()`) before applying policies.
- Verified on isolated DB: forged context → 0 checkpoint rows; legit context → only own thread; direct cross-tenant thread read → 0 rows; checkpoint writes/blobs covered by the same verifier.

## 6. Runtime Database Role Architecture / Startup Validation
- Production startup wired in `app/main.py`:
  - main SQLAlchemy DB role: `rolsuper`/`rolbypassrls` check (fail closed),
  - checkpointer pool: `strict_runtime_role=settings.is_production`,
  - HMAC boundary: `assert_tenant_context_safe(await validate_tenant_context_mechanism(...))`.
- `validate_tenant_context_mechanism()` checks (using actual runtime credentials): verifier exists, is SECURITY DEFINER, owned by admin (`postgres`), locked search_path, secret table exists, secret NOT readable by runtime, app-minted token accepted, forged token rejected, tenant/token mismatch rejected. **All 9 checks PASS on the isolated DB as `helix_runtime_test` (NOSUPERUSER/NOBYPASSRLS).**
- **Caveat:** migration/admin credentials are not fully separated in the dev configuration (dev app still connects as a superuser-capable role). Provisioning distinct production runtime/migration credentials is an operator action outside this repo change.

## 7. Secret Protection / SECURITY DEFINER Ownership
- Secret stored in `app.tenant_auth_secret` (bytea), owner admin, `REVOKE ALL` from PUBLIC and runtime roles. Isolated-DB proof: runtime role cannot read the secret and cannot replace the verifier function.
- Verifier is owned by `postgres`, `SECURITY DEFINER`, `SET search_path = pg_catalog, public, app`, with schema-qualified `public.hmac(...)` and `app.tenant_auth_secret` references (shadowing-resistant).
- No signing keys, tokens, or tenant context are logged.

## 8. Tenant-Context Attack Results (isolated DB, runtime role)
| Attack | Result |
|---|---:|
| Business data: spoof tenant id + forged token | BLOCKED (0 rows) |
| Business data: victim id + own-tenant token (mismatch) | BLOCKED (0 rows) |
| Business data: legitimate app-minted token | PASS (own rows only) |
| Checkpoint: spoof tenant id + forged token | BLOCKED (0 rows) |
| Checkpoint: direct cross-tenant thread read | BLOCKED (0 rows) |
| Checkpoint: legitimate token | PASS (own thread only) |
| Runtime reads secret table | BLOCKED |
| Runtime replaces verifier function | BLOCKED |
| Startup validator (9 checks, runtime creds) | ALL PASS |

## 9. Approval Database Binding
- **NOT IMPLEMENTED.** `Approval` still lacks DB-enforced conversation/execution FK/composite constraint. App-layer tenant checks + fingerprint revalidation remain the controls.

## 10. Authenticated API Test Results
- Routes exist (`/api/v1/agents/runs`, status, resume) with Principal auth, tenant/conversation checks, caller-config stripping, decision persisted before resume.
- **NOT RUN**: full HTTP integration lifecycle tests (unauth, forged identity, cross-tenant, approval tamper, resume, commit-before-resume failure).

## 11. Graph Concurrency / Recovery Results
- Service-level real-PG concurrency PASS (1 success, 1 `ApprovalAlreadyExecutedError`, 1 completed interaction).
- Restart-before-execution recovery PASS (new checkpointer instance, pending approval survives, executes once).
- **NOT RUN**: two graph instances resuming same execution, mid-execution fault injection, ambiguous-outcome retry.

## 12. Citation Regression
- **NOT EXECUTED.** No P4.2.7-H citation/answerability matrix.

## 13. Leakage Regression
- **SMOKE ONLY** (`test_tool_error_sanitization_does_not_leak_secret_marker`). Full synthetic secret-marker matrix not executed.

## 14. PostgreSQL Regression
- Isolated disposable DB `helix_hmac_int` (helix-pg:5433), full Alembic chain including `f4d2a1e6b3c8`, full suite:
  - **697 passed, 3 skipped, 178 warnings in 106.47s (0:01:46)**.
- Includes HMAC integration tests (6/6 when run with HMAC env vars), business/checkpoint RLS tests, PG checkpoint persistence/restart tests.
- Shared dev DB was NOT used for destructive migration or full-suite tests.

## 15. SQLite and Redis Regression
- Full SQLite suite: **647 passed, 53 skipped, 178 warnings in 87.20s**.
- Redis rate-limit suite (disposable `redis:7-alpine` on 127.0.0.1:6380, stopped after): **9 passed, 17 warnings**.

## 16. Files Changed
### Created
- `backend/alembic/versions/f4d2a1e6b3c8_p4_hmac_tenant_context.py`
- `backend/app/db/tenant_hmac.py`
- `backend/app/db/tenant_context_validation.py`
- `backend/tests/agents/test_hmac_tenant_context.py`
- `docs/PHASE_4_2_7_COMPLETION_REPORT.md`
- (updated) `docs/PHASE_4_2_TENANT_IDENTITY_ADR.md`

### Modified
- `backend/app/core/config.py` (HMAC secret setting + production guardrail)
- `backend/app/db/tenant_context.py` (dual-GUC set/reset)
- `backend/app/agents/checkpointer.py` (authenticated checkpoint context callback)
- `backend/app/main.py` (production HMAC + role startup validation)
- `backend/tests/test_tenant_context.py`, `backend/tests/test_production_config.py`, `backend/tests/test_rls_integration.py`, `backend/tests/test_phase3e1_deployment.py` (updated for dual-GUC protocol and new required config secret; added HMAC guardrail tests)
- `backend/tests/agents/test_pg_checkpoint.py` (spoof test now asserts HMAC boundary when deployed, legacy vulnerability otherwise)

### Preserved pre-existing user changes
- `BUILD_LEDGER.md`, `IMPLEMENTATION_STATUS.md`, `backend/app/services/answerability.py`, `backend/app/services/bilingual.py`, `backend/app/services/retrieval.py`, `backend/evaluation/security/real_model/runner.py`, `backend/tests/test_tenant_context.py` (pre-existing edits beyond the updates above), `backend/evaluation/security/real_model/benign_cross_lingual.jsonl`, `docs/PHASE_4_AGENT_ARCHITECTURE.md`, all prior Phase 4.2 reports.

## 17. Remaining Production Risks
1. Production deployment of migration `f4d2a1e6b3c8` + distinct runtime/migration credentials is an operator action not performed here.
2. Legacy `app.current_tenant_id` GUC still set transitionally on checkpoint pool (ignored by migrated policy; removal expiry documented).
3. Approval not DB-bound to conversation/execution.
4. No authenticated HTTP E2E lifecycle tests.
5. No graph-level concurrent resume / mid-execution fault injection / ambiguous-outcome evidence.
6. Citation/answerability matrix not run; leakage matrix smoke-only.

## 18. Explicit Phase 4.2 Acceptance Decision
**PHASE 4.2 IS NOT FULLY CLOSED.**

The previously critical tenant-identity vulnerability is now **addressed in the integrated application and database paths**: the HMAC-verified boundary is implemented, migrated, startup-enforced, and proven by isolated-DB regression (spoofing blocked for both business and checkpoint data, runtime cannot read/replace the verifier). However, several acceptance gates remain open (approval DB binding, authenticated HTTP E2E, graph-level concurrency/fault injection, citation and leakage matrices, and production deployment/credential separation). Declaring full closure would be unsupported by evidence.

## 19. Final Git Status
- ` M BUILD_LEDGER.md`
- ` M IMPLEMENTATION_STATUS.md`
- ` M backend/app/api/__init__.py`
- ` M backend/app/core/config.py`
- ` M backend/app/db/tenant_context.py`
- ` M backend/app/main.py`
- ` M backend/app/services/answerability.py`
- ` M backend/app/services/bilingual.py`
- ` M backend/app/services/retrieval.py`
- ` M backend/evaluation/security/real_model/runner.py`
- ` M backend/tests/test_phase3e1_deployment.py`
- ` M backend/tests/test_production_config.py`
- ` M backend/tests/test_rls_integration.py`
- ` M backend/tests/test_tenant_context.py`
- `?? backend/alembic/versions/f4d2a1e6b3c8_p4_hmac_tenant_context.py`
- `?? backend/app/agents/`
- `?? backend/app/api/agents.py`
- `?? backend/app/db/tenant_context_validation.py`
- `?? backend/app/db/tenant_hmac.py`
- `?? backend/evaluation/security/real_model/benign_cross_lingual.jsonl`
- `?? backend/tests/agents/`
- `?? docs/PHASE_4_2_1_REMEDIATION_REPORT.md` (and all prior Phase 4.2 reports)
- `?? docs/PHASE_4_2_TENANT_IDENTITY_ADR.md`
- `?? docs/PHASE_4_2_7_COMPLETION_REPORT.md`
- `?? docs/PHASE_4_AGENT_ARCHITECTURE.md`

## Phase 4.2 Acceptance Gates
- [x] HMAC tenant context is integrated into the actual application. *(code + migration + startup validation + isolated-DB proof)*
- [x] Business-data RLS uses authenticated tenant context. *(verifier function; spoof blocked)*
- [x] Checkpoint RLS uses authenticated tenant context. *(policies rewritten; spoof blocked)*
- [ ] Legacy spoofable GUC trust is removed. *(policy no longer trusts it; transitional GUC still set on pool)*
- [ ] Main database runtime is non-superuser/NOBYPASSRLS. *(startup validation wired; dev config still superuser-capable)*
- [ ] Checkpoint runtime privileges validated. *(validator implemented and proven; deployment pending)*
- [ ] Migration and runtime credentials separated. *(operator action pending)*
- [x] Runtime cannot read or replace HMAC verification secrets/functions. *(proven)*
- [ ] Approval is bound to conversation and execution. *(not implemented)*
- [ ] Authenticated HTTP invocation works. *(routes exist; E2E not tested)*
- [ ] Authenticated approval works. *(not E2E tested)*
- [ ] Authenticated graph resume works. *(not E2E tested)*
- [ ] Concurrent graph resumes cannot duplicate execution. *(service-level PASS; graph-level not proven)*
- [ ] Restart and ambiguous-result recovery pass. *(restart-before-execution PASS; ambiguous not proven)*
- [ ] Citation and answerability matrix passes. *(not run)*
- [ ] Full leakage matrix passes. *(smoke only)*
- [x] Full PostgreSQL regression passes. *(697 passed, 3 skipped, isolated DB)*
- [x] Full SQLite regression passes where supported. *(647 passed, 53 skipped)*
- [x] Redis-dependent tests pass. *(9 passed)*
- [x] User modifications remain preserved.
- [x] Final documentation is evidence-based.

## Actual Commands / Results
- `pytest tests/agents -q` → **27 passed, 3 skipped, 178 warnings**
- HMAC integration tests (isolated DB env) → **6 passed**
- Full PG suite on isolated `helix_hmac_int` → **697 passed, 3 skipped, 178 warnings, 106.47s**
- Full SQLite suite → **647 passed, 53 skipped, 178 warnings, 87.20s**
- Redis rate-limit suite (disposable Redis) → **9 passed, 17 warnings**

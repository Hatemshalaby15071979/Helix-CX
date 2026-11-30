# Phase 4.2.4 Acceptance Report — Final Runtime Security & End-to-End Acceptance

## 1. Verified Starting HEAD
- Branch: `main`
- HEAD: `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged)
- No reset/clean/stash/overwrite/commit/push/deploy.
- `BUILD_LEDGER.md` and `IMPLEMENTATION_STATUS.md` not modified.

## 2. Initial Git Status
- `M BUILD_LEDGER.md`, `M IMPLEMENTATION_STATUS.md`
- `M backend/app/api/__init__.py`, `M backend/app/main.py`
- `M backend/app/services/answerability.py`, `M backend/app/services/bilingual.py`, `M backend/app/services/retrieval.py`
- `M backend/evaluation/security/real_model/runner.py`, `M backend/tests/test_tenant_context.py`
- `?? backend/app/agents/`, `?? backend/app/api/agents.py`, `?? backend/tests/agents/`, prior phase docs/untracked files preserved.

## 3. Actual Runtime Database Roles
- **Application main SQLAlchemy engine**: still configured from `settings.DATABASE_URL` (dev default commonly superuser postgres). Not validated/enforced as non-superuser/NOBYPASSRLS.
- **Checkpoint saver pool**: uses same DB URL by default; now created with `strict_runtime_role=settings.is_production` in `app/main.py` lifespan. In production this will fail startup if role is superuser/bypassrls.
- **Admin/migration separation**: not fully separated. Checkpointer `setup()` runs on the same configured pool/role. No dedicated migration/admin credential path.
- **Runtime test role**: `helix_runtime_test` (NOSUPERUSER, NOBYPASSRLS) exists in dev helix-pg and was used for RLS evidence.

## 4. Startup Privilege Enforcement
| Check | Result | Evidence |
|---|---:|---|
| `validate_runtime_role()` inspects rolsuper/rolbypassrls | PASS | `backend/app/agents/checkpointer.py` |
| `create_checkpoint_manager(strict_runtime_role=True)` rejects unsafe role | PASS (code path) | checkpointer.py |
| Production startup wires strict checkpointer role validation | PASS | `app/main.py`: `create_checkpoint_manager(strict_runtime_role=settings.is_production)` |
| Main SQLAlchemy engine role validated at startup | NOT DONE | blocker |
| Full protected-table ownership/privilege/RLS startup assertions | NOT DONE | blocker |
| Silent elevated fallback | NOT PRESENT | no fallback added |

## 5. Tenant GUC Spoofing Assessment
- **RLS policies**: `thread_id LIKE 'agent-' || current_setting('app.current_tenant_id', true) || '-%'` on checkpoints/writes/blobs, ENABLE+FORCE RLS.
- **Pool safety**: configure+check callbacks set GUC on connection create/checkout. Reuse test PASS: `test_pg_checkpoint_connection_reuse_no_tenant_leak`.
- **Critical finding (evidence)**: `test_pg_checkpoint_rls_guc_spoofable_by_same_role` PASS — same non-superuser runtime role can `set_config('app.current_tenant_id', <other_tenant>)` and read another tenant checkpoint row.
- **Conclusion**: Current GUC-backed RLS is **not an independent defense against arbitrary SQL execution by the same DB role**. It is a defense-in-depth boundary effective when tenant context is set only by trusted app code and arbitrary SQL is not exposed. A stronger design (tenant-specific DB principals, trusted checkpoint access service, or cryptographically authenticated tenant context enforced by restricted DB boundary) is required for that stronger threat model. Not implemented.

## 6. Checkpoint RLS Results
| Test | Result |
|---|---:|
| RLS enabled/forced on checkpoints/writes/blobs | PASS (inspection) |
| Runtime role cannot SELECT/UPDATE/DELETE other tenant checkpoints | PASS |
| Runtime role cannot SELECT/DELETE other tenant writes/blobs | PASS |
| Missing tenant context fails closed | PASS |
| Saver runtime role with other tenant GUC cannot read tenant A tuple | PASS |
| Connection reuse tenant context safety | PASS |
| GUC spoofability by same runtime role (threat model) | PASS (documents limitation) |

## 7. Approval-Conversation Database Relationship
- **NOT IMPLEMENTED**. `Approval` has no DB-enforced conversation/execution binding (no conversation_id FK/constraint). Agent API checks tenant ownership and graph revalidates, but DB-level approval-conversation-execution binding is missing.

## 8. Authenticated HTTP Tests
- **NOT RUN**. Agent API routes exist (`POST /api/v1/agents/runs`, `GET /api/v1/agents/runs/{conversation_id}/{turn_index}`, `POST /api/v1/agents/runs/{conversation_id}/{turn_index}/resume`) with auth/tenant checks, but no FastAPI HTTP integration test suite was added/executed.

## 9. Concurrent Graph Resume Evidence
- **Service-level real PG**: `test_pg_concurrent_approved_execution_single_business_action` PASS — 1 success, 1 `ApprovalAlreadyExecutedError`, 1 completed interaction.
- **Graph-level**: NOT RUN (no two-LangGraph-instance concurrent resume test).

## 10. Fault-Injection Evidence
- **Restart-before-execution recovery**: PASS (`test_pg_checkpoint_restart_recovery_new_checkpointer_instance`).
- **NOT RUN**: restart after approval commit before resume dispatch, restart during execution, DB connection interruption during execution, ambiguous outcome retry, concurrent API resume.

## 11. Idempotency Results
- Approval row lock, status/expiry/fingerprint/approver checks, `executed_at` replay guard, savepoint, persisted interaction/audit.
- Real PG concurrent execution: single business action. 
- External side effects: no transactional outbox/effectively-once external proof.

## 12. Citation and Answerability Matrix
- **NOT EXECUTED**. No P4.2.4-F matrix tests run.

## 13. Leakage Test Matrix
- **SMOKE ONLY**. `test_tool_error_sanitization_does_not_leak_secret_marker` PASS. Full synthetic secret-marker matrix not executed.

## 14. Redis-Dependent Test Results
- Disposable Redis started: `docker run -d --rm --name helix-test-redis -p 127.0.0.1:6380:6379 redis:7-alpine` (stopped after tests).
- `cd backend && .venv/bin/python -m pytest tests/test_phase3f_rate_limit.py -q` → **9 passed, 17 warnings in 0.83s**.
- Prior 5 failures were environment-dependent (Redis 6380 unavailable), not reproduced with isolated disposable Redis.

## 15. Full PostgreSQL Regression
- **NOT RUN**. No safe isolated disposable PostgreSQL test database provisioned; shared dev `helix` DB unsafe for destructive/full regression (and has RLS/policy mutations).

## 16. SQLite Regression
- Default full suite (P4.2.3 pass, before this pass's minor changes): **635 passed, 5 failed, 50 skipped, 177 warnings in 88.01s**; the 5 failures were rate-limit tests requiring Redis 6380. With disposable Redis, rate-limit file is 9 passed. Full sqlite suite not rerun end-to-end in this pass.

## 17. Files Changed
### Modified
- `backend/app/agents/checkpointer.py` — GUC check callback, `validate_runtime_role`, `strict_runtime_role`.
- `backend/app/main.py` — production strict checkpoint runtime role validation.
- `backend/app/api/__init__.py`, `backend/app/main.py` — agent router registration (prior pass).
- `backend/tests/agents/test_pg_checkpoint.py` — RLS/runtime-role/reuse/spoofability/concurrency PG tests.
- `backend/tests/agents/test_security_matrix.py` — sanitization smoke.

### Created
- `backend/app/api/agents.py`
- `docs/PHASE_4_2_3_COMPLETION_REPORT.md`
- `docs/PHASE_4_2_3_FINAL_ACCEPTANCE_REPORT.md`
- `docs/PHASE_4_2_4_ACCEPTANCE_REPORT.md`

## 18. Outstanding Blockers
1. Actual app SQLAlchemy runtime role not enforced as non-superuser/NOBYPASSRLS; admin/migration/runtime separation incomplete.
2. GUC spoofable by same DB role - RLS not independent against arbitrary SQL execution by same role; stronger design not implemented.
3. Approval-conversation-execution DB binding missing.
4. Authenticated HTTP E2E integration tests missing.
5. Graph-level concurrent resume and fault injection missing.
6. Citation/answerability matrix missing.
7. Leakage matrix incomplete.
8. Full PG regression in isolated disposable DB not run.
9. Full SQLite regression not rerun this pass (rate-limit subset validated with disposable Redis).

## 19. Final Git Status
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
- `?? docs/PHASE_4_AGENT_ARCHITECTURE.md`

## Final Acceptance Gates
- [ ] Actual application runtime uses non-superuser/NOBYPASSRLS credentials. *(production checkpoint startup check wired; main SQLAlchemy/admin separation not enforced)*
- [ ] Startup rejects privileged runtime configuration. *(checkpoint pool in production; main DB not covered)*
- [ ] Tenant context spoofing threat is addressed or explicitly accepted only under a documented and enforced threat model. *(documented with evidence; not mitigated by stronger design)*
- [x] Pooled tenant context is safe. *(configure+check GUC, reuse test PASS; exception/cancellation stress limited)*
- [ ] Approval is database-bound to conversation and execution. *(not implemented)*
- [ ] Authenticated HTTP invocation works. *(route exists; E2E not tested)*
- [ ] Authenticated approval/resume works. *(route exists; E2E not tested)*
- [ ] Decision persistence precedes graph resume. *(code path; E2E not proven)*
- [ ] Concurrent graph resume cannot duplicate execution. *(service-level PG PASS; graph-level not proven)*
- [ ] Restart and ambiguous-outcome recovery are validated. *(restart-before-execution PASS; ambiguous/fault injection not run)*
- [ ] Citation and answerability regression passes. *(not run)*
- [ ] Sensitive-data leakage matrix passes. *(smoke only)*
- [x] Redis-dependent tests are validated in an isolated environment. *(disposable redis:7-alpine, 9/9 pass)*
- [ ] Full PostgreSQL regression passes. *(not run in isolated disposable DB)*
- [ ] Full SQLite regression passes where supported. *(rate-limit subset validated; full suite not rerun this pass)*
- [x] User changes are preserved.
- [x] Final report is evidence-based.

## Actual Commands / Results
- `cd backend && .venv/bin/python -m pytest tests/agents -q` → **24 passed, 178 warnings, 12.41s**
- `docker run -d --rm --name helix-test-redis -p 127.0.0.1:6380:6379 redis:7-alpine` (disposable) + `pytest tests/test_phase3f_rate_limit.py -q` → **9 passed, 17 warnings, 0.83s**; container stopped.
- Default sqlite full suite (P4.2.3): **635 passed, 5 failed, 50 skipped, 177 warnings, 88.01s** (5 rate-limit env-dependent failures explained by Redis 6380 absence).

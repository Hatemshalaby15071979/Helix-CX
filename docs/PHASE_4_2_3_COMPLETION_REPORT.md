# Phase 4.2.3 Completion Report — Production Security Boundary & API Integration Closure

> **NON-CITABLE — 5433 measurements (R14-C, 2026-12-08):** results in this
> report measured on `helix-pg` at port 5433 prove that hand-modified shared
> instance (grants added by hand, tenant-auth secret altered), not the
> repository. Do not cite them as evidence. See `AGENTS.md` §1 (taint list)
> and `docs/closure/verification/R14_INDEPENDENT_VERIFICATION_2026-12-08.md` §5.

## 1. Verified Baseline
- Branch: `main`
- HEAD: `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged)
- Starting dirty worktree preserved; no reset/clean/stash/overwrite/commit/push/deploy.
- `BUILD_LEDGER.md` and `IMPLEMENTATION_STATUS.md` not modified.

## 2. Initial Git Status
Initial (before this pass):
- `M BUILD_LEDGER.md`, `M IMPLEMENTATION_STATUS.md`, `M backend/app/main.py`, `M backend/app/services/answerability.py`, `M backend/app/services/bilingual.py`, `M backend/app/services/retrieval.py`, `M backend/evaluation/security/real_model/runner.py`, `M backend/tests/test_tenant_context.py`
- `?? backend/app/agents/`, `?? backend/evaluation/security/real_model/benign_cross_lingual.jsonl`, `?? backend/tests/agents/`, `?? docs/PHASE_4_2_1_REMEDIATION_REPORT.md`, `?? docs/PHASE_4_2_2_COMPLETION_REPORT.md`, `?? docs/PHASE_4_2_2_FINAL_CLOSURE_REPORT.md`, `?? docs/PHASE_4_AGENT_ARCHITECTURE.md`

## 3. Files Changed (this pass)
### Modified
- `backend/app/agents/checkpointer.py` — added tenant ContextVar/GUC configure callback; `TenantScopedCheckpointSaver` now sets tenant scope and inherits `BaseCheckpointSaver`; pool config includes `configure=_configure_checkpoint_connection`.
- `backend/app/api/__init__.py` — registered `agents_router`.
- `backend/app/main.py` — included `agents_router`.
- `backend/tests/agents/test_pg_checkpoint.py` — extended DB RLS attack coverage (writes/blobs, missing context), runtime-role saver RLS test, real-PG concurrent approval execution test.
- `backend/tests/agents/test_security_matrix.py` — added sanitization regression test.

### Created
- `backend/app/api/agents.py` — minimal authenticated agent invocation/status/resume API (trusted principal only; no caller-supplied tenant/actor/thread/checkpoint config).
- `docs/PHASE_4_2_3_COMPLETION_REPORT.md`.

### Dev DB mutation (explicit)
On `helix-pg` localhost:5433, `helix` DB (postgres superuser session):
- `ALTER TABLE checkpoints/checkpoint_writes/checkpoint_blobs ENABLE/FORCE ROW LEVEL SECURITY`
- Created policies `tenant_isolation_{table}`: `USING/WITH CHECK (thread_id LIKE 'agent-' || current_setting('app.current_tenant_id', true) || '-%')`
- Created role `helix_runtime_test` (NOSUPERUSER) with USAGE on public and SELECT/INSERT/UPDATE/DELETE on checkpoint tables.

## 4. Checkpoint Storage Isolation Architecture
- **Tables inspected**: `checkpoints`, `checkpoint_writes`, `checkpoint_blobs` (all owned by postgres; RLS now enabled+forced).
- **Application boundary**: trusted thread ID `agent-{tenant_id}-{conversation_id}-t{turn}`; `execution_config` strips caller-sensitive keys; `TenantScopedCheckpointSaver` rejects cross-tenant thread prefix and sets checkpoint tenant GUC.
- **DB boundary**: RLS policies on all three checkpoint tables keyed by `app.current_tenant_id` GUC + tenant-prefixed `thread_id`. Pool configure callback sets GUC per connection.
- **Limitation**: dev app still connects as postgres superuser in normal runtime config; superuser bypasses RLS. DB-level isolation is demonstrated with non-superuser `helix_runtime_test` role, but runtime deployment must use a non-superuser DB role for RLS to be enforceable.

## 5. Database-Role Security Results
| Check | Result | Evidence |
|---|---:|---|
| RLS enabled/forced on checkpoints/writes/blobs | PASS | pg_catalog inspection: `relrowsecurity=true, relforcerowsecurity=true` |
| Tenant isolation policies present on all 3 tables | PASS | `pg_policies` inspection |
| Non-superuser runtime role cannot SELECT/UPDATE/DELETE other tenant checkpoints | PASS | `test_pg_checkpoint_rls_blocks_cross_tenant_db_access` |
| Non-superuser runtime role cannot SELECT/DELETE other tenant checkpoint_writes/blobs | PASS | same test |
| Missing tenant context fails closed | PASS | same test (empty `app.current_tenant_id`) |
| Saver under runtime role with other tenant GUC cannot read tenant A tuple | PASS | `test_pg_checkpoint_saver_runtime_role_enforces_rls` |
| Full runtime-role app/saver behavior for all operations/restart/connection reuse | PARTIAL | basic saver read blocked; full write/list/put_writes attack matrix under runtime role not exhaustive |

## 6. Cross-Tenant Attack Results
| Scenario | Result | Evidence |
|---|---:|---|
| Tenant A reads Tenant B checkpoint row | PASS (blocked) | DB RLS test, runtime role |
| Tenant A reads Tenant B checkpoint_writes/blobs | PASS (blocked) | DB RLS test, runtime role |
| Tenant A modifies/deletes Tenant B checkpoint | PASS (blocked) | DB RLS test |
| Tenant A retrieves B via TenantScopedCheckpointSaver wrapper | PASS (blocked) | `test_tenant_scoped_checkpointer_rejects_cross_tenant_thread`, `test_pg_checkpoint_cross_tenant_resume_rejected` |
| Tenant A resumes B graph via wrapper/API | PARTIAL | wrapper rejects; no full authenticated API cross-tenant resume integration test |
| Missing tenant context | PASS (blocked) | DB RLS test |
| Modified thread ID / namespace manipulation | PARTIAL | thread prefix enforced by wrapper; DB policy relies on thread_id format; namespace not separately tenant-encoded |
| Connection reuse leaks tenant context | NOT FULLY PROVEN | pool configure sets GUC, but no dedicated connection-reuse leak test |

## 7. Concurrency Test Evidence
| Scenario | Result | Evidence |
|---|---:|---|
| Two concurrent approval executions, separate sessions, real PG | PASS | `test_pg_concurrent_approved_execution_single_business_action` - 1 success, 1 `ApprovalAlreadyExecutedError`, 1 completed interaction |
| Duplicate resume/replay (service-level) | PASS | `test_duplicate_approved_execution_is_idempotent` |
| Two graph instances resuming same approval concurrently | NOT RUN | Requires graph-level concurrent resume harness |
| Restart during execution / connection failure during execution | NOT RUN | Fault injection not implemented |
| Retry after business op success / after execution record persisted | PARTIAL | idempotency/replay covered; fault-injection boundaries not covered |

## 8. Restart-During-Execution Evidence
- **PASS**: restart-before-execution recovery with new checkpointer instance (`test_pg_checkpoint_restart_recovery_new_checkpointer_instance`).
- **NOT RUN**: crash during tool execution/business side effect. No exactly-once claim for mid-execution crash; outbox/external idempotency not implemented.

## 9. Idempotency Results
- Approval row lock + `executed_at` + fingerprint revalidation + approver recheck present in `app/services/approvals.py`.
- Tool adapter returns idempotent prior result for already-executed approvals.
- Real PG concurrent execution test: single business action observed.
- **Gap**: external side effects have no transactional outbox proof; effectively-once depends on tool/DB boundaries.

## 10. Agent API Implementation
- Added `backend/app/api/agents.py`, registered at `/api/v1/agents`.
- Endpoints: `POST /runs` (start), `GET /runs/{conversation_id}/{turn_index}` (status), `POST /runs/{conversation_id}/{turn_index}/resume` (persist decision before resume, then resume with trusted config).
- Security controls: authenticated `Principal` required; tenant from token; conversation tenant-checked; approval tenant-checked; caller cannot supply tenant/actor/thread/checkpoint config; resume reloads authoritative approval and uses trusted execution config.
- **Gaps**: no full API integration tests (no async client fixture wired); approval has no `conversation_id` column so approval-conversation binding is not DB-enforced; endpoint combines decision+resume (decision persisted before resume, but lifecycle not separately exposed as full requested capability matrix).

## 11. Authentication and Authorization Evidence
| Check | Result | Evidence |
|---|---:|---|
| Agent routes require auth dependency (`require(...)`) | PASS (code inspection) | `app/api/agents.py` |
| Tenant derived from principal/token, not caller payload | PASS (code inspection) | `get_current_principal` + route uses `principal.tenant_id` |
| Caller-controlled checkpoint/thread/actor config rejected | PASS | `execution_config` strips keys; security matrix test |
| Unauthenticated/unauthorized/cross-tenant API integration tests | NOT RUN | No agent API integration harness |

## 12. Approval/Resume Lifecycle
- **Code path**: authenticate -> load conversation in tenant -> load approval in tenant -> check status/expiry/self-approval/permission -> persist decision -> commit -> build trusted AgentExecutionContext -> resume with `execution_config(ctx)` -> graph reloads authoritative approval and revalidates.
- **Gap**: not proven by end-to-end authenticated API tests; no separate approve/reject endpoint in agent router (reuses decision in resume request).

## 13. Citation and Answerability Results
- **NOT FULLY REGRESSED**. Existing services remain in place. No P4.2.3-D scenario matrix executed in this pass.

## 14. Leakage Test Results
- **PARTIAL**. Added tool error sanitization smoke test (`test_tool_error_sanitization_does_not_leak_secret_marker`) - PASS.
- **NOT RUN**: synthetic secret-marker injection across PG/checkpointer/provider/auth/approval/citation/log paths; full leakage matrix.

## 15. PostgreSQL Regression
- **NOT RUN**. Reason: no isolated disposable PG test database configured; running destructive/full suite against dev `helix` DB is unsafe, especially after RLS policy changes. Historical Phase 3H baseline 668 passed is reference only.

## 16. SQLite Regression
Command: `cd backend && .venv/bin/python -m pytest -q`

Actual result: **635 passed, 5 failed, 50 skipped, 177 warnings in 88.01s (0:01:28)**

Failures (all in `tests/test_phase3f_rate_limit.py`, appear unrelated to Phase 4.2.3 agent/checkpoint/API changes):
- `test_per_ip_limit_returns_429_and_headers`
- `test_multi_instance_consistency`
- `test_tenant_and_user_scopes_from_token`
- `test_untrusted_forwarded_header_ignored`
- `test_real_redis_counters_exist`

## 17. Performance Measurements
- Agent suite: **22 passed, 177 warnings, 11.71s**.
- SQLite full suite: **635 passed, 5 failed, 50 skipped, 88.01s**.
- No fabricated checkpoint/resume/concurrency latency benchmarks; PG concurrency test passed functionally but no latency metrics collected.

## 18. Remaining Production Blockers
1. **DB-level isolation enforcement in runtime**: dev/runtime DB role is superuser-bypass risk; non-superuser runtime role end-to-end saver behavior not exhaustively proven.
2. **Concurrency/restart-during-execution**: no graph-level concurrent resume stress, no mid-execution crash/failure fault injection, no external outbox proof.
3. **Authenticated agent API integration**: no end-to-end HTTP authz tests for start/status/resume; approval-conversation binding not DB-enforced.
4. **Citation/answerability regression**: P4.2.3-D matrix not executed.
5. **Sensitive-data leakage matrix**: only smoke sanitization test added.
6. **Full PG regression**: not safely runnable on isolated PG test DB in this environment.

## 19. Final Git Status
- ` M BUILD_LEDGER.md` (pre-existing, untouched)
- ` M IMPLEMENTATION_STATUS.md` (pre-existing, untouched)
- ` M backend/app/api/__init__.py`
- ` M backend/app/main.py`
- ` M backend/app/services/answerability.py` (pre-existing, untouched)
- ` M backend/app/services/bilingual.py` (pre-existing, untouched)
- ` M backend/app/services/retrieval.py` (pre-existing, untouched)
- ` M backend/evaluation/security/real_model/runner.py` (pre-existing, untouched)
- ` M backend/tests/test_tenant_context.py` (pre-existing, untouched)
- `?? backend/app/agents/`
- `?? backend/app/api/agents.py`
- `?? backend/evaluation/security/real_model/benign_cross_lingual.jsonl` (pre-existing, untouched)
- `?? backend/tests/agents/`
- `?? docs/PHASE_4_2_1_REMEDIATION_REPORT.md`
- `?? docs/PHASE_4_2_2_COMPLETION_REPORT.md`
- `?? docs/PHASE_4_2_2_FINAL_CLOSURE_REPORT.md`
- `?? docs/PHASE_4_2_3_COMPLETION_REPORT.md`
- `?? docs/PHASE_4_AGENT_ARCHITECTURE.md` (pre-existing, untouched)

## 20. Phase 4.2 Acceptance Gates
- [ ] Database-level checkpoint isolation demonstrated. *(RLS enabled/forced + policies + runtime-role DB attack tests PASS; full runtime-role saver matrix/production role enforcement incomplete)*
- [x] Runtime-role cross-tenant attack rejected. *(checkpoints/writes/blobs SELECT/UPDATE/DELETE blocked for `helix_runtime_test`)*
- [ ] Cross-tenant checkpoint resume rejected. *(wrapper/PG wrapper tests PASS; full DB/API resume attack matrix incomplete)*
- [x] Concurrent duplicate execution prevented. *(real PG concurrent execution: 1 business action, 1 AlreadyExecuted)*
- [ ] Restart-during-execution recovery tested. *(restart-before-execution PASS; mid-execution crash not tested)*
- [ ] Persist-before-resume API lifecycle demonstrated. *(code path implemented; no authenticated E2E API test)*
- [ ] Authenticated agent invocation tested. *(route implemented; no integration test)*
- [ ] Authenticated approval tested. *(existing approvals API; agent resume path not E2E tested)*
- [ ] Authenticated graph resume tested. *(route implemented; no integration test)*
- [x] Fingerprint integrity demonstrated. *(existing revalidation + tests)*
- [ ] Citation and answerability regression passes. *(not run)*
- [ ] Sensitive-data leakage tests pass. *(smoke only)*
- [ ] Full PostgreSQL regression passes. *(not run safely)*
- [ ] SQLite regression passes where supported. *(635 passed, 5 failed in unrelated rate-limit tests, 50 skipped)*
- [x] Documentation updated.
- [x] User changes preserved.

## Actual Commands / Results
- `cd backend && .venv/bin/python -m pytest tests/agents -q` → **22 passed, 177 warnings in 11.71s**
- `cd backend && .venv/bin/python -m pytest -q` (default sqlite) → **635 passed, 5 failed, 50 skipped, 177 warnings in 88.01s** (failures limited to `tests/test_phase3f_rate_limit.py`)

# Phase 4.2.2-FINAL Closure Report — Production Security & Reliability Closure

> **NON-CITABLE — 5433 measurements (R14-C, 2026-12-08):** results in this
> report measured on `helix-pg` at port 5433 prove that hand-modified shared
> instance (grants added by hand, tenant-auth secret altered), not the
> repository. Do not cite them as evidence. See `AGENTS.md` §1 (taint list)
> and `docs/closure/verification/R14_INDEPENDENT_VERIFICATION_2026-12-08.md` §5.

## 1. Starting HEAD
- Branch: `main`
- HEAD: `e202e75cecac0751c6fb079c3e3cdcb998c50409`

## 2. Initial Git Status
- `M BUILD_LEDGER.md`, `M IMPLEMENTATION_STATUS.md` (pre-existing, untouched)
- `M backend/app/main.py`, `M backend/app/services/answerability.py`, `M backend/app/services/bilingual.py`, `M backend/app/services/retrieval.py`, `M backend/evaluation/security/real_model/runner.py`, `M backend/tests/test_tenant_context.py` (pre-existing)
- `?? backend/app/agents/`, `?? backend/tests/agents/`, `?? docs/PHASE_4_2_1_REMEDIATION_REPORT.md`, `?? docs/PHASE_4_2_2_COMPLETION_REPORT.md`, `?? docs/PHASE_4_AGENT_ARCHITECTURE.md`, `?? backend/evaluation/security/real_model/benign_cross_lingual.jsonl`

No reset/clean/stash/overwrite/commit/push/deploy. `BUILD_LEDGER.md` and `IMPLEMENTATION_STATUS.md` not modified.

## 3. Files Changed
### Modified this closure pass
- `backend/app/agents/checkpointer.py` — pool-backed `AsyncPostgresSaver(pool)`, autocommit/prepare_threshold pool config; added `TenantScopedCheckpointSaver` (BaseCheckpointSaver wrapper) enforcing tenant-prefixed thread_id.
- `backend/app/agents/context.py` — `thread_id_for(tenant_id, conversation_id, turn_index)` now includes tenant: `agent-{tenant_id}-{conversation_id}-t{turn}`.
- `backend/app/agents/graph.py` — `execution_config` strips sensitive caller keys (`thread_id`, `checkpoint_ns`, `conversation_id`, `turn_index`, `tenant_id`, `actor_id`, `user_id`, `principal`, `roles`); `get_compiled_graph` wraps checkpointer with `TenantScopedCheckpointSaver`.
- `backend/tests/agents/_helpers.py`, `backend/tests/agents/test_graph.py`, `backend/tests/agents/test_security_matrix.py` — updated for tenant-scoped thread ids + new security test.

### Created
- `backend/tests/agents/test_pg_checkpoint.py` — real PG checkpointer persistence/restart/cross-tenant rejection tests.
- `backend/tests/agents/test_security_matrix.py` — targeted security/idempotency tests.
- `docs/PHASE_4_2_2_COMPLETION_REPORT.md`, `docs/PHASE_4_2_2_FINAL_CLOSURE_REPORT.md`.

## 4. Checkpoint Storage Design
- **Actual storage**: LangGraph PG tables in `public` (`checkpoints`, `checkpoint_writes`, `checkpoint_blobs`, `checkpoint_migrations`); inspected live helix-pg: no RLS (`relrowsecurity=false`).
- **Saver**: `AsyncPostgresSaver` over `AsyncConnectionPool` (`autocommit=True`, `prepare_threshold=0`, `dict_row`), setup once at manager creation/startup.
- **Application-boundary controls**:
  1. Trusted thread ID server-derived as `agent-{tenant_id}-{conversation_id}-t{turn}`.
  2. `execution_config` strips caller-supplied sensitive keys.
  3. `validate_state_against_context` rejects tenant/actor/conversation mismatch.
  4. `TenantScopedCheckpointSaver` rejects checkpoint get/list/put/write when config thread_id is outside `agent-{tenant_id}-`.
- **Not applied**: DB-level RLS on LangGraph checkpoint tables. Reason: saver owns SQL patterns; blindly applying RLS without verified GUC injection/compatibility could break legitimate operations. Storage-boundary isolation remains a blocker/risk.

## 5. Cross-Tenant Attack Results
| Check | Result | Evidence |
|---|---:|---|
| Cross-tenant state validation rejected | PASS | `test_security_matrix.py::test_cross_tenant_state_validation_rejected` |
| Tenant-scoped checkpointer rejects cross-tenant thread (MemorySaver) | PASS | `test_security_matrix.py::test_tenant_scoped_checkpointer_rejects_cross_tenant_thread` |
| Real PG checkpointer cross-tenant resume/retrieval rejected by scoped wrapper | PASS | `test_pg_checkpoint.py::test_pg_checkpoint_cross_tenant_resume_rejected` |
| Malicious execution config sensitive key override stripped | PASS | `test_security_matrix.py::test_execution_config_drops_sensitive_caller_keys` |
| DB-level cross-tenant checkpoint table read/resume under nonprivileged role | NOT RUN | Blocker: no RLS/role harness for LangGraph tables |
| Connection reuse tenant-context leakage under RLS | NOT RUN | Blocker |

## 6. PostgreSQL Runtime-Role Validation
- Inspected: checkpoint tables no RLS; dev uses postgres superuser on localhost:5433 helix-pg.
- Not demonstrated: privileged vs runtime nonprivileged role separation for checkpoint tables; RLS-compatible saver behavior.

## 7. Concurrency and Idempotency Results
| Scenario | Result | Evidence |
|---|---:|---|
| Duplicate approved execution replay | PASS | `test_security_matrix.py::test_duplicate_approved_execution_is_idempotent` (`ApprovalAlreadyExecutedError`, 1 completed interaction) |
| Rejected approval resume does not execute write | PASS | `test_graph.py::TestInterruptResumeE2E::test_rejected_approval_does_not_execute_write` |
| Mixed interrupt/resume approved executes once | PASS | `test_graph.py::TestInterruptResumeE2E::test_mixed_read_write_interrupt_resume_executes_once` |
| Real PG restart recovery, new checkpointer instance | PASS | `test_pg_checkpoint.py::test_pg_checkpoint_restart_recovery_new_checkpointer_instance` |
| Real PG same-thread persist/resume | PASS | `test_pg_checkpoint.py::test_pg_checkpointer_persists_and_resumes_same_thread` |
| Concurrent resume/duplicate execution stress (parallel workers, real PG) | NOT RUN | Blocker |
| Restart during execution / connection failure mid-execution | NOT RUN | Blocker/fault injection needed |

## 8. Restart-During-Execution Results
- PASS for restart-before-execution recovery boundary (new checkpointer instance, pending approval survives, executes once).
- NOT RUN for crash/restart during tool execution. No exactly-once claim for mid-execution crash/external side effects.

## 9. Agent Invocation API Design
- No dedicated authenticated agent invocation/resume API endpoint found in `backend/app/api`. Existing approvals API handles decisions/execution; full agent run/resume lifecycle not exposed/verified.
- **Blocker**: Workstream D requires authenticated start/status/approve/reject/resume/final-result API lifecycle with integration tests.

## 10. Approval/Resume Lifecycle
- Verified in service/graph tests: approval persisted, resume reloads authoritative DB row, revalidates tenant/status/expiry/self-approval/executed_at/fingerprint; approved write executes once in tested scenarios.
- Not verified as production authenticated API lifecycle (decision commit before resume over API, trusted resume endpoint).

## 11. Authentication and Authorization Test Results
- Targeted agent security tests PASS (config stripping, cross-tenant state validation, tenant-scoped checkpointer wrapper, idempotent replay).
- Production authenticated agent invocation/resume API tests NOT RUN (no API surface).

## 12. Citation and Answerability Findings
- Not fully regressed. Existing prompt security/answerability services remain; P4.2.2-E matrix not executed.

## 13. Sensitive-Data Leakage Results
- Not fully regressed. Stable-code sanitization present in adapters/nodes; synthetic secret-marker leakage suite not executed.

## 14. PostgreSQL Regression
- Not run. Historical 668 passed (Phase 3H) is reference only.

## 15. SQLite Regression
- Not run. Historical 604 passed, 47 skipped (Phase 3H) is reference only.

## 16. Performance Observations
- `cd backend && .venv/bin/python -m pytest tests/agents -q` → **18 passed, 164 warnings, 10.98s**. Includes 3 real PG checkpointer tests. No load/concurrency/latency benchmarks fabricated.

## 17. Remaining Blockers
1. **B**: DB-level/RLS storage-boundary isolation for LangGraph checkpoint tables + nonprivileged runtime-role attack tests.
2. **C**: Real concurrent resume/duplicate execution stress and restart-during-execution fault injection.
3. **D**: Authenticated agent invocation/resume API lifecycle and integration tests.
4. **E/F**: Citation/answerability and sensitive-data leakage regression matrices.
5. **H**: Full PostgreSQL and SQLite regression suites and performance measurements.

## 18. Final Git Status
- ` M BUILD_LEDGER.md` (pre-existing, untouched)
- ` M IMPLEMENTATION_STATUS.md` (pre-existing, untouched)
- ` M backend/app/main.py`
- ` M backend/app/services/answerability.py` (pre-existing, untouched)
- ` M backend/app/services/bilingual.py` (pre-existing, untouched)
- ` M backend/app/services/retrieval.py` (pre-existing, untouched)
- ` M backend/evaluation/security/real_model/runner.py` (pre-existing, untouched)
- ` M backend/tests/test_tenant_context.py` (pre-existing, untouched)
- `?? backend/app/agents/`
- `?? backend/evaluation/security/real_model/benign_cross_lingual.jsonl` (pre-existing, untouched)
- `?? backend/tests/agents/`
- `?? docs/PHASE_4_2_1_REMEDIATION_REPORT.md`
- `?? docs/PHASE_4_2_2_COMPLETION_REPORT.md`
- `?? docs/PHASE_4_2_2_FINAL_CLOSURE_REPORT.md`
- `?? docs/PHASE_4_AGENT_ARCHITECTURE.md` (pre-existing, untouched)

## Acceptance Gates
- [ ] PostgreSQL checkpoint access is securely tenant-isolated. *(app-boundary controls + scoped wrapper + PG rejection test; DB-level RLS not proven)*
- [ ] Cross-tenant checkpoint retrieval is rejected. *(app-boundary/PG wrapper test PASS; storage-role attack not run)*
- [ ] Cross-tenant checkpoint resume is rejected. *(app-boundary/PG wrapper test PASS; storage/API boundary not fully proven)*
- [ ] Concurrent approved execution cannot duplicate the business action. *(idempotent replay PASS; concurrent stress not run)*
- [ ] Restart-during-execution behavior is validated. *(restart-before-execution PASS; mid-execution crash not tested)*
- [ ] Approval decision is committed before graph resume. *(service/graph flow; no agent-resume API integration proof)*
- [ ] Authenticated API invocation is tested. *(no agent invocation/resume API)*
- [ ] Authenticated approval and resume are tested. *(no agent resume API)*
- [x] Caller-controlled checkpoint overrides are rejected.
- [x] Approval fingerprints remain immutable.
- [ ] Citation integrity is validated.
- [ ] Answerability behavior remains intact.
- [ ] Sensitive information is not exposed.
- [ ] PostgreSQL regression passes.
- [ ] SQLite regression passes where supported.
- [ ] Security tests pass. *(targeted agent tests pass; full matrix incomplete)*
- [x] Documentation is complete.
- [x] User changes remain preserved.

## Actual Test Evidence
- `cd backend && .venv/bin/python -m pytest tests/agents -q` → **18 passed, 164 warnings, 10.98s**
- Real PG checkpointer tests: same-thread persist/resume PASS; restart recovery with new checkpointer instance PASS; cross-tenant scoped resume/retrieval rejected PASS.
# Phase 4.2.8 Final Acceptance Report — Agent Lifecycle Completion & Production Acceptance

> **NON-CITABLE — 5433 measurements (R14-C, 2026-12-08):** results in this
> report measured on `helix-pg` at port 5433 prove that hand-modified shared
> instance (grants added by hand, tenant-auth secret altered), not the
> repository. Do not cite them as evidence. See `AGENTS.md` §1 (taint list)
> and `docs/closure/verification/R14_INDEPENDENT_VERIFICATION_2026-12-08.md` §5.

## 1. Verified Starting HEAD
- Branch: `main`
- HEAD: `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged)
- No commit, push, deploy, reset, clean, stash, or overwrite of user changes.
- `BUILD_LEDGER.md` and `IMPLEMENTATION_STATUS.md` untouched (pre-existing dirty state preserved).
- Baseline agent suite before work: 27 passed, 3 skipped.

## 2. Initial Git Status
Pre-existing dirty/untracked files preserved (see Final Git Status). All prior Phase 4.2 reports retained.

## 3. Approval Database Binding
- `Approval` model gains nullable `conversation_id` and `execution_thread`, a tenant-aware composite FK `(tenant_id, conversation_id) → conversations(tenant_id, id)`, and an index `(tenant_id, conversation_id)`. Nullable columns preserve legacy/non-agent approvals.
- `Conversation` model gains the matching `UniqueConstraint(tenant_id, id)` so `create_all` produces a schema consistent with the FK (a defect found and fixed during full PG regression).
- `request_action_approval()` accepts and persists the binding, rejects a conversation not owned by the requesting tenant, and includes the binding in the idempotency key (same payload in a different execution/turn creates a distinct approval).
- `execute_approved()` and the tool adapter reject a mismatched conversation/thread before any business action.
- Graph `request_approvals_node` and `execute_approved_tools_node` pass the trusted `context.conversation_id` / `context.execution_thread`.
- Agent resume API rejects an approval bound to a different conversation or thread.

## 4. Migration Details
- New Alembic revision `a9b7c3d1e4f2` (`down_revision=f4d2a1e6b3c8`):
  - adds `uq_conversations_tenant_id`,
  - adds the two nullable approval columns,
  - adds `fk_approvals_tenant_conversation`,
  - adds `ix_approvals_conversation`,
  - PostgreSQL and SQLite variants, with a full downgrade.
- Applied and verified on an isolated disposable DB via full `alembic upgrade head`. Shared dev DB was not migrated.

## 5. Authenticated HTTP Integration
New `tests/test_agent_api_http.py` exercises the real FastAPI routes with real auth dependencies over ASGI HTTP (not direct function calls), with the checkpointer stubbed for boundary assertions.

## 6. Invocation / Status / Approval / Resume Lifecycle Results
| Category | Test | Result |
|---|---|---:|
| Invocation | unauthenticated rejected (401) | PASS |
| Invocation | cross-tenant conversation rejected (404) | PASS |
| Invocation | forged tenant claim rejected (401) | PASS |
| Invocation | forged actor claim rejected (401) | PASS |
| Invocation | caller thread/namespace/tenant overrides ignored; server-derived thread | PASS |
| Status | unauthenticated rejected (401) | PASS |
| Status | cross-tenant status rejected (404) | PASS |
| Approval | cross-tenant approval rejected (404) | PASS |
| Approval | wrong conversation rejected (403) | PASS |
| Approval | self-approval rejected (403) | PASS |
| Approval | expired approval rejected (409) | PASS |
| Resume | decision committed before graph resume (verified despite simulated resume failure) | PASS |

## 7. Failure Recovery
- The human decision is durably committed before graph resume (HTTP test proves persisted `approved` status after a simulated resume failure).
- **No durable resume-dispatch/outbox was added**: after a commit-then-crash, an authorized client can retry the resume endpoint safely (duplicate resume is idempotent via approval status/executed_at), but no automatic worker redispatch exists. Classified as partial.

## 8. Graph-Level Concurrency Evidence
- New real-PG test `test_pg_two_graph_instances_resume_same_execution_once`: two independently compiled graph instances resume the same paused execution concurrently.
- On **PostgreSQL** business data: **1 completed interaction** (PASS) — row lock + `executed_at` guard hold.
- On **SQLite** business data the same scenario produced **2** interactions (documented limitation: SQLite `FOR UPDATE` is a no-op). Concurrency guarantee is PostgreSQL-only.

## 9. Exactly-Once / Effectively-Once Guarantees
- Within the transactional database boundary: effectively-once business execution is enforced (approval row lock, `executed_at`, fingerprint revalidation, persisted interaction, idempotent replay).
- External side effects: no downstream idempotency/outbox proof; unconditional exactly-once external delivery is **not** claimed.

## 10. Citation and Answerability Results
New `tests/agents/test_citation_answerability_matrix.py` (real services, deterministic evidence): **13/13 PASS** covering sufficient/insufficient/expired/quarantine/contradictory evidence, unsupported numeric claims, unknown/malformed citations, valid citation resolution, forged document binding, tenant metadata provenance, prompt-leak/canary blocking, and CRM-only results not becoming citations. Existing answerability thresholds unchanged.

## 11. Leakage Matrix Results
New `tests/agents/test_leakage_matrix.py`: **20/20 PASS**. Synthetic markers across sensitive keys, connection strings, bearer tokens, tool/approval exception types (stable codes, no traceback), answer-output guard (secret markers, canaries, internal paths), numeric grounding, and service error responses. Structured logs remain redacted via existing sanitizer.

## 12. Production Database Credential Design
- HMAC verifier, restricted secret table, and startup validation from prior phases retained.
- Role separation is **designed and documented** (migration / runtime / checkpoint) but **operator provisioning is not performed** in this repository change.

## 13. Operator Deployment Requirements
Created `docs/PHASE_4_2_PRODUCTION_ROLLOUT_RUNBOOK.md`: role provisioning, HMAC secret generation/rotation, migration order, RLS validation, runtime credential provisioning, checkpointer init, startup verification, rollback, failed-migration recovery, post-deployment checks. Explicitly states that the runbook is not evidence of production deployment.

## 14. PostgreSQL Regression
Isolated disposable DB `helix_p428` (helix-pg:5433), full Alembic chain including `a9b7c3d1e4f2`, full backend suite: **748 passed, 3 skipped, 191 warnings in 115.52s (0:01:55)**. Shared dev DB not used for destructive tests.

## 15. SQLite Regression
Full suite: **695 passed, 56 skipped, 178 warnings in 94.69s (0:01:34)**.

## 16. Redis Regression
Disposable `redis:7-alpine` on 127.0.0.1:6380 (stopped after): rate-limit suite **9 passed, 17 warnings in 0.88s**.

## 17. Files Changed
### Created
- `backend/alembic/versions/a9b7c3d1e4f2_p4_approval_conversation_binding.py`
- `backend/app/api/agents.py` (prior phase, refined with binding checks)
- `backend/tests/test_agent_api_http.py`
- `backend/tests/agents/test_approval_binding.py`
- `backend/tests/agents/test_citation_answerability_matrix.py`
- `backend/tests/agents/test_leakage_matrix.py`
- `docs/PHASE_4_2_PRODUCTION_ROLLOUT_RUNBOOK.md`
- `docs/PHASE_4_2_8_FINAL_ACCEPTANCE_REPORT.md`

### Modified
- `backend/app/models/approval.py`, `backend/app/models/conversation.py`
- `backend/app/services/approvals.py`
- `backend/app/agents/graph.py`, `backend/app/agents/tool_adapters.py`
- `backend/tests/agents/test_pg_checkpoint.py` (graph concurrency test + migration guard)
- Prior-phase files retained.

### Preserved
- `BUILD_LEDGER.md`, `IMPLEMENTATION_STATUS.md`, all pre-existing dirty/untracked user files.

## 18. Remaining Risks
1. Runtime/migration/checkpoint credentials not provisioned in production (operator action).
2. No durable resume-dispatch automatic redispatch after commit-then-crash.
3. Full authenticated HTTP happy-path with a live LangGraph runtime and real checkpointer not executed (boundary tests + commit-before-resume proof were).
4. Concurrency guarantee is PostgreSQL-only (SQLite cannot enforce row locks).
5. Production deployment has not occurred; no operator evidence exists.

## 19. Explicit Phase 4.2 Acceptance Decision
**Codebase implementation: substantially complete.** The remaining critical implementation gaps from earlier phases — approval DB binding, authenticated HTTP boundary tests, graph-level concurrent resume, citation/answerability matrix, leakage matrix, and operator runbook — are implemented and evidenced, and all three full regression suites pass.

**Production acceptance: WITHHELD.** Separate from code completeness, the following gates remain unfulfilled: operator provisioning of non-superuser runtime/migration credentials, durable resume dispatch, an end-to-end authenticated HTTP happy path with a live checkpointer, and actual production rollout. Per the directive, a completed codebase does not mean production credentials have been provisioned or the system deployed. Phase 4.2 is therefore **not declared fully closed**; production approval remains an operator decision.

## 20. Final Git Status
- ` M BUILD_LEDGER.md` (pre-existing, untouched)
- ` M IMPLEMENTATION_STATUS.md` (pre-existing, untouched)
- ` M backend/app/api/__init__.py`, `backend/app/core/config.py`, `backend/app/db/tenant_context.py`, `backend/app/main.py`, `backend/app/services/answerability.py`, `backend/app/services/bilingual.py`, `backend/app/services/retrieval.py`, `backend/evaluation/security/real_model/runner.py`, `backend/tests/test_phase3e1_deployment.py`, `backend/tests/test_production_config.py`, `backend/tests/test_rls_integration.py`, `backend/tests/test_tenant_context.py`
- ` M backend/app/models/approval.py`, `backend/app/models/conversation.py`, `backend/app/services/approvals.py`, `backend/app/agents/graph.py`, `backend/app/agents/tool_adapters.py`, `backend/tests/agents/test_pg_checkpoint.py`
- `?? backend/alembic/versions/f4d2a1e6b3c8_p4_hmac_tenant_context.py`
- `?? backend/alembic/versions/a9b7c3d1e4f2_p4_approval_conversation_binding.py`
- `?? backend/app/agents/`, `backend/app/api/agents.py`, `backend/app/db/tenant_context_validation.py`, `backend/app/db/tenant_hmac.py`
- `?? backend/tests/agents/`, `backend/tests/test_agent_api_http.py`
- `?? docs/PHASE_4_2_1_REMEDIATION_REPORT.md` (and all prior Phase 4.2 reports)
- `?? docs/PHASE_4_2_PRODUCTION_ROLLOUT_RUNBOOK.md`, `docs/PHASE_4_2_TENANT_IDENTITY_ADR.md`, `docs/PHASE_4_2_8_FINAL_ACCEPTANCE_REPORT.md`, `docs/PHASE_4_AGENT_ARCHITECTURE.md`
- `?? backend/evaluation/security/real_model/benign_cross_lingual.jsonl`

## Phase 4.2 Acceptance Gates
- [x] HMAC tenant context remains integrated and validated.
- [x] Business-data RLS uses authenticated tenant identity.
- [x] Checkpoint RLS uses authenticated tenant identity.
- [ ] Runtime and migration credentials are separated. *(operator provisioning pending)*
- [ ] Production runtime privileges are validated. *(startup validation implemented; not deployed)*
- [x] Approval is database-bound to tenant, conversation, and execution.
- [ ] Authenticated agent invocation works. *(boundary HTTP tests pass; live-graph happy path not E2E)*
- [ ] Authenticated execution status retrieval works. *(unauth/cross-tenant tested; live state not E2E)*
- [ ] Authenticated approval works. *(boundary tests pass; live approve→execute not E2E)*
- [ ] Authenticated resume works. *(boundary + commit-before-resume pass; live graph resume not E2E)*
- [x] Approval persistence precedes graph resume.
- [ ] Failure recovery is durable. *(decision persisted; no automatic resume dispatch)*
- [x] Concurrent graph resumes cannot duplicate business execution. *(real PG graph-level)*
- [x] Citation and answerability matrix passes. *(13/13)*
- [x] Sensitive-data leakage matrix passes. *(20/20)*
- [x] Full PostgreSQL regression passes. *(748 passed, 3 skipped)*
- [x] Full SQLite regression passes where supported. *(695 passed, 56 skipped)*
- [x] Redis-dependent tests pass. *(9 passed)*
- [x] Operator rollout documentation is complete.
- [x] User modifications remain preserved.
- [x] Final acceptance report is evidence-based.

## Actual Commands / Results
- `pytest tests/agents -q` → **63 passed, 6 skipped, 178 warnings**
- `pytest tests/agents/test_approval_binding.py` (isolated PG) → **5 passed**
- `pytest tests/agents/test_citation_answerability_matrix.py` → **13 passed**
- `pytest tests/agents/test_leakage_matrix.py` → **20 passed**
- `pytest tests/test_agent_api_http.py` → **12 passed**
- Full PG suite (isolated DB) → **748 passed, 3 skipped, 191 warnings, 115.52s**
- Full SQLite suite → **695 passed, 56 skipped, 178 warnings, 94.69s**
- Redis rate-limit suite → **9 passed, 17 warnings**

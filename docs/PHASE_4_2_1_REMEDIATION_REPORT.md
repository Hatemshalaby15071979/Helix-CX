# Phase 4.2.1 LangGraph Remediation Report

## Scope
Remediation pass on the existing Phase 4.2.1 agent implementation in `backend/app/agents/` without rebuilding the app, preserving the ten-node architecture, and reusing existing services (`approvals`, `tool_registry`, `retrieval`, `prompt_security`, `answers/chat`).

## Baseline
- Starting point from checkpoint: `tests/agents/test_graph.py` had `4 failed, 5 passed`.
- Main observed defect: LangGraph state channels lost across execution because `StateGraph(dict)` treated state as a single channel in LangGraph 1.2.x; final result collapsed to `final_response` only.
- Repo had pre-existing modified/untracked files; no changes were made to `BUILD_LEDGER.md` or `IMPLEMENTATION_STATUS.md`.

## Changes Implemented

### 1. Graph state integrity (P0)
- Added `AgentGraphState(TypedDict, total=False)` in `backend/app/agents/state.py` and switched graph compilation to `StateGraph(AgentGraphState)`.
- Normalized node updates via `_normalize/_state_update` so Pydantic models/UUIDs are checkpoint-safe dict/primitives.
- Preserved `final_response` as structured response while keeping `llm_response` as raw text.
- Added `has_pending_approvals` to agent state for explicit join routing.

### 2. Mixed READ/WRITE lane correctness (P0)
- Replaced parallel fan-out on shared AsyncSession with sequential lane execution: READ then WRITE then `approval_join`. This avoids concurrent SQLAlchemy AsyncSession use while preserving both lane nodes and “exactly once per lane” behavior.
- Routing now uses `llm_tool_proposal` with fallback to trusted context initial input.

### 3. HITL interrupt/resume (P0)
- Preserved `human_approval_node` interrupt-based pause using `langgraph.types.interrupt`.
- Revalidation on resume reloads authoritative approval row from DB, verifies tenant, status, expiry, self-approval, executed-at, and action fingerprint before allowing execution.
- Added MemorySaver interrupt/resume E2E tests proving:
  - mixed READ+WRITE pauses at interrupt
  - approved decision persisted in DB then resumed on same thread executes write exactly once
  - rejected decision does not execute write

### 4. Approved execution idempotency (P1)
- `execute_approved_tool` adapter now returns stored completed interaction result when approval is already executed, supporting replay/idempotent behavior.
- Underlying `app.services.approvals.execute_approved` remains the authoritative row-lock/fingerprint/executed_at guard.

### 5. Max-turn escalation / control flow (P1)
- Added max-turn guard in `security_scan_input_node` setting `requires_human` + `escalation_reason=max_turns_exceeded`.
- Added `security_scan_input` conditional routing to `escalate` for max-turn/blocked-injection short-circuit.
- Routed `escalate -> format_response -> END` so escalations produce structured final responses.

### 6. Checkpointer lifecycle wiring (P1/P0 support)
- Wired `AsyncPostgresSaver`/pool manager into FastAPI lifespan in `backend/app/main.py` with startup init, app-state flags, and shutdown close. Startup is fail-open outside production and fatal in production.

### 7. Config hardening
- `execution_config` continues to derive trusted `thread_id`, `checkpoint_ns`, conversation/turn from server context; caller-supplied sensitive keys are dropped/ignored.
- Existing test covers malicious caller thread_id/checkpoint_ns override.

## Test Evidence
Environment: project venv, Python 3.14, SQLite test DB fixtures, MemorySaver for interrupt/resume tests.

Commands run:
```bash
cd backend && .venv/bin/python -m pytest tests/agents/test_graph.py -q
cd backend && .venv/bin/python -m pytest tests/agents -q
```

Results:
- `tests/agents/test_graph.py`: **11 passed, 125 warnings** (final run)
- `tests/agents`: **11 passed, 125 warnings**

Key passing coverage:
- ten documented nodes present / start-end wiring
- server-owned execution config rejects malicious thread/checkpoint override
- no-tool, read-only, write-only, mixed routing lane behavior
- max-turn escalation
- mixed READ/WRITE interrupt/resume with persisted approval and exactly-once write execution
- rejected approval resume path does not execute write

## P0/P1 Status

| Item | Status | Notes |
|---|---|---|
| Correct `interrupt()`/resume with same trusted `thread_id` and durable Postgres checkpointing | Partially verified | Interrupt/resume proven with MemorySaver and same trusted thread config; Postgres checkpointer manager wired in lifespan, but real Postgres checkpoint integration test not added in sqlite-default test run. |
| Mixed READ/WRITE fan-out/sync correctness | Fixed/verified in tests | Sequential lane execution prevents shared-session concurrency hazards; both lanes run once in mixed test. |
| Tool registry semantics | Partially verified | Existing registry/adapter checks preserved; no new exhaustive registry-semantics matrix added in this pass. |
| Trusted principal propagation | Implemented | Nodes bind trusted `AgentExecutionContext`; state re-anchored/validated via `_state_from`/`validate_state_against_context`. |
| Managed checkpointer lifecycle/tenant security | Partially implemented | App lifespan creates/closes pool manager; tenant isolation relies on tenant-bound sessions and trusted context validation. Cross-tenant checkpoint replay test not added. |
| Execution config security-sensitive key protection | Verified (basic) | Malicious thread_id/checkpoint_ns override test passes. |
| Exactly-once approved execution | Improved/partially verified | Adapter returns stored result on already-executed; approvals service retains row lock/executed_at guard. Restart-recovery/concurrency stress not fully tested. |
| State/response integrity | Fixed | TypedDict graph state prevents channel collapse; final_response structured separately from llm_response. |
| Sanitized error handling | Mostly present | Adapters return stable error codes; no broad new error-sanitization tests added. |
| Escalation routing | Improved/verified (basic) | Max-turn and scan-output escalation route to escalate->format_response. |
| Citation/answerability integrity | Not fully remediated in this pass | Existing security/output scan retained; no new citation/answerability regression suite added. |
| Validated tool proposals | Present | Proposal validation and server-controlled key rejection remain in tool_policy/decide_tools. |

## Known Gaps / Follow-ups
- Add real PostgreSQL checkpointer integration tests (skip-gated when Postgres unavailable) covering restart recovery and cross-tenant checkpoint isolation.
- Add security tests for malicious config payloads beyond thread_id/checkpoint_ns, cross-tenant replay attempts, and approval resume revalidation edge cases.
- Add concurrency/idempotency stress tests for approved execution replay-after-restart.
- Add citation/answerability integrity regression tests and any needed prompt/output gate fixes.
- Consider removing module-global `_routing_ctx` fallback by making routing fully state/context safe under concurrent executions.
- Production graph invocation API/resume endpoint wiring should ensure decisions are persisted before resume and use same trusted thread/config.

## Files Touched/Created (this pass)
- `backend/app/agents/graph.py` (state schema use, routing, max-turn guard, escalation path, revalidation hardening)
- `backend/app/agents/state.py` (AgentGraphState, has_pending_approvals)
- `backend/app/agents/tool_adapters.py` (idempotent already-executed replay result)
- `backend/app/main.py` (checkpoint manager lifespan wiring)
- `backend/tests/agents/test_graph.py` (interrupt/resume E2E coverage)
- `docs/PHASE_4_2_1_REMEDIATION_REPORT.md` (this report)

## Safety/Process Notes
- Did not modify `BUILD_LEDGER.md` or `IMPLEMENTATION_STATUS.md`.
- Did not commit, push, or deploy.
- Preserved pre-existing unrelated modifications/untracked files.
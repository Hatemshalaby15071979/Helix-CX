# Phase 4.4 — Multi-Agent Coordination Architecture

## 0. Baseline
This phase extends Phase 4.3 without redesigning the Supervisor or specialists.
Phase 4.2 governance (HMAC tenant identity, RLS, approval, outbox, tool registry,
checkpointing) remains the execution foundation.

## 1. Supervisor planning
The Supervisor produces a `SupervisorPlan` containing typed `AgentTask`s. Planning
remains server-side; an LLM may propose an intent/dependency shape, but every field
is validated. Capabilities are intersected with the authenticated `Principal`'s
verified permissions — the planner cannot create permissions.

## 2. Dependency-aware task model
`TaskNode` extends `AgentTask` with:
- `depends_on`: tuple of prerequisite task IDs,
- `requires_outputs`: tuple of dependency task IDs whose successful results are mandatory,
- `optional`: whether failure may be tolerated,
- `priority`, `max_attempts`, `failure_policy`,
- `state`: PENDING → READY → PROCESSING → COMPLETED/PARTIAL/RETRY/FAILED/CANCELLED/EXPIRED.

Task IDs remain deterministic (uuid5 of parent + agent + intent + input).

## 3. Dependency graph validation (`app/agents/planning.py`)
`validate_task_graph()` enforces:
- supported specialist identities only,
- no self-delegation,
- no unknown dependency references,
- no cycles (DFS),
- bounded depth (`MAX_DEPENDENCY_DEPTH=3`),
- bounded delegation count and total execution budget,
- tenant/actor consistency across all tasks,
- no WRITE task may be parallelized (WRITE always routes to the Phase 4.2 governed graph).

Invalid plans are rejected with a stable reason and force escalation; they never
produce executable tasks.

## 4. Scheduling & parallel execution (`app/agents/scheduler.py`)
- Tasks with no prerequisites form an independent wave. Independent **READ**
  tasks execute concurrently via `asyncio.gather` with per-task timeouts.
- Each concurrent task receives its **own SQLAlchemy AsyncSession** created from
  the parent engine; no `AsyncSession` is shared across concurrent branches.
  On non-PostgreSQL dialects (SQLite StaticPool) the scheduler falls back to
  sequential execution, because a single pooled connection cannot safely back
  concurrent transactions. This is documented and tested.
- Dependent tasks execute only after prerequisite completion; missing required
  results cause deterministic failure/escalation of dependents.
- Concurrency is capped (`MAX_PARALLEL_SPECIALISTS=2`), retries are bounded, and
  cancellation propagates to sibling tasks when a required task fails.

## 5. Result arbitration (`app/agents/arbitration.py`)
Deterministic rules keep facts and generated text separate:
- Evidence refs and tool refs are only accepted from `AgentResult` fields, never
  parsed from summaries.
- Duplicate evidence refs are deduplicated by chunk/document id.
- Conflicting evidence (same document, different excerpt) is marked unresolved
  and forces a qualified response or escalation.
- Confidence is bounded and never upgrades a summary into verified evidence.
- Fabricated citation ids (not present in any result) are discarded.
- Specialist security flags are never suppressed.

## 6. Persistent recovery
Task identity, dependencies, state, attempts and results are checkpoint-safe
dicts in `MultiAgentState` and persisted by the existing `AsyncPostgresSaver`
with tenant-scoped checkpointing. Deterministic IDs + persisted results prevent
duplicate delegation/execution after restart. No second queue is introduced; the
Phase 4.2 outbox remains the durable dispatch mechanism for consequential work.

## 7. Escalation & human control
Escalation triggers: unresolved conflicts, required-task failure, deadline
exceeded, explicit human request, security guard, ambiguous intent, approval
required. Escalation carries tenant/conversation, evidence refs, task history,
pending approval refs, reason and recommended action. No unapproved WRITE is
executed; approval stays in the existing authenticated, tenant-bound API.

## 8. Observability
New low-cardinality Prometheus metrics for plans (generated/rejected), specialist
invocations/outcomes/latency/retries/timeouts, coordination (concurrent count,
conflict/partial counts) and delegation depth. No raw prompts, tenant ids or
conversation content in labels. Trace/execution correlation uses existing IDs.

## 9. Evaluation methodology
See `docs/PHASE_4_4_EVALUATION_METHODOLOGY.md`. A reproducible bilingual corpus
and runner support deterministic, LLM-proposed, validated-proposal and full
workflow modes. Real-provider mode is gated on explicit credentials; when absent,
the harness reports an external blocker and never fabricates results.

## 10. Security inheritance
All specialists use trusted identity; agent-to-agent outputs are untrusted data.
Prompt injection, evidence quarantine, citation validation, output guard, RLS,
HMAC tenant context and audit logging remain unchanged and are regression-tested.

## 11. Bilingual behavior
Arabic-only, English-only and mixed messages keep their detected language through
planning, task inputs, arbitration and final response. Terminology is preserved;
answerability and security thresholds are not relaxed.

## 12. Production operator gap
Codebase acceptance is separate from operator provisioning and deployment; those
remain pending.

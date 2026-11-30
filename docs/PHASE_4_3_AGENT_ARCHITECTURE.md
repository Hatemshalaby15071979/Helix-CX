# Phase 4.3 — Multi-Agent Architecture (Supervisor + Specialists)

## Scope
This is a **native extension** of the Phase 4.2 governed orchestration core. It does
not replace the ten-node LangGraph graph, HMAC tenant identity, RLS, approval
engine, outbox, tool registry, or any security control. Every specialist executes
inside the existing trusted `AgentExecutionContext` and reuses existing services.

## 1. Supervisor architecture
The Supervisor is a top-level LangGraph `StateGraph` whose nodes:
1. classify customer intent (server-side rules + **untrusted LLM proposal**),
2. build a bounded, validated `SupervisorPlan` of typed `AgentTask`s,
3. dispatch tasks to specialists,
4. aggregate structured `AgentResult`s,
5. produce the final response via the existing output guard / citation logic,
6. decide escalation.

The Supervisor **never** expands permissions, changes tenant/actor identity,
grants tools, overrides approvals/answerability/injection defenses, or invents
evidence. Routing is a proposal validated by server-side orchestration logic.

## 2. Specialist responsibilities
| Agent | Responsibility | Existing services reused |
|---|---|---|
| Knowledge Agent | hybrid retrieval, evidence relevance, citation refs | `retrieval.retrieve`, `answerability`, `prompt_security`, `citations` |
| CRM Agent | customer/history/cases lookup, permitted WRITE proposals | `tool_registry.dispatch_tool`, approval engine |
| Customer Support Agent | evidence-grounded answer, missing-info detection | `chat`, RAG refs, answerability |
| Escalation Agent | unresolved/security/conflict detection, handoff summary | existing escalation state, audit |

## 3. Interaction model & routing
- LLM proposes an intent label; server validates it against an allowlist and the
  authenticated principal's permissions. Invalid/unknown proposals fall back to
  the safe Customer Support path.
- Routing examples: knowledge → Knowledge; account → CRM; general → Support;
  complaint/unresolved → Escalation; combined → CRM + Knowledge (parallel only
  with independent sessions).
- WRITE work is **not** executed by a specialist directly: it delegates to the
  existing Phase 4.2 governed graph (approval → resume dispatch → tool adapter).

## 4. Typed contracts (`app/agents/contracts.py`)
- `AgentTask`: `task_id`, `parent_execution_id`, `conversation_id`,
  `tenant_id`, `requester_id`, `assigned_agent`, `intent`, `validated_input`,
  `approved_capabilities`, `max_steps`, `deadline_seconds`, `status`.
- `AgentResult`: `agent`, `task_id`, `status`, `summary`, `evidence_refs`,
  `citation_refs`, `tool_refs`, `approval_refs`, `requires_escalation`,
  `confidence`, `error` (structured, stable code only).
- `EvidenceRef` is factual evidence; `summary` is generated text. They are kept
  in separate fields so consumers cannot confuse the two. No hidden reasoning
  is exposed.

## 5. Shared state & checkpoints
`MultiAgentState` extends the existing `AgentGraphState` channels with
`supervisor_plan`, `agent_tasks`, `agent_results`, `delegation_count`,
`lineage`, and `handoff`. All values are checkpoint-safe dict/list/primitives.
The existing `AsyncPostgresSaver` + `TenantScopedCheckpointSaver` and HMAC GUC
apply unchanged; child tasks inherit the parent thread/tenant identity.

## 6. Delegation lifecycle, limits, error handling
- Bounded: `MAX_DELEGATIONS`, `MAX_SPECIALIST_INVOCATIONS`, recursion cap,
  per-task timeout, bounded retries with backoff, loop detection on repeated
  (agent,intent,input) signatures, cancellation propagation.
- Errors become stable codes in `AgentResult.error`; raw exceptions never reach
  users or cross-agent messages.
- Partial results are handled explicitly; conflicts are surfaced to the
  Supervisor/Escalation rather than silently merged.

## 7. Tool governance, security boundaries
- All specialists use the same `Principal`-derived context; agent-to-agent
  messages are **untrusted data**. No specialist can expand its own capability
  set. The Supervisor cannot grant tools via LLM delegation.
- Inherited controls: HMAC tenant validation, business/checkpoint RLS, tenant
  thread scoping, prompt-injection scanning, evidence quarantine, answerability,
  citations, approval fingerprints, persistent idempotency, output guard,
  redaction, audit events.

## 8. Persistence & lineage
Supervisor and specialist tasks are persisted as part of the checkpoint state;
task IDs are deterministic from (parent execution, agent, intent, input hash) to
prevent duplicate delegation. Tool and approval references point at existing
persisted rows. Restart recovery reuses the Phase 4.2 checkpoint/outbox path.

## 9. Observability & bilingual behavior
Every task/result/handoff emits a structured audit event via the existing audit
service. The Supervisor preserves the customer's original language (`ar`/`en`)
when consolidating results; Arabic citations and RTL text are passed through
unchanged. Answerability/security thresholds are not relaxed for bilingual input.

## 10. Production operator gap
Codebase implementation and automated tests are separate from operator
provisioning (production roles, secrets, RLS verification) and deployment.

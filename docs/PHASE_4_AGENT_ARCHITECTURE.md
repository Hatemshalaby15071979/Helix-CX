# Phase 4: Helix-CX AI Agent System — Architecture Discovery & Design

**Version:** 1.0  
**Date:** 2026-11-29  
**Status:** P4.1 Complete — Ready for P4.2 Implementation  
**Baseline Commit:** e202e75 (Phase 3H production-readiness sign-out)

---

## 1. Executive Summary

This document captures the **Architecture Discovery (P4.1)** for the Helix-CX AI Agent System. It defines how LangGraph orchestration will integrate with the existing Phase 3H production-ready infrastructure to deliver governed, auditable, human-in-the-loop AI agents for the Arabic Enterprise Contact Centre.

### 1.1 Scope

| Workstream | Description | Status |
|------------|-------------|--------|
| **P4.1** | Architecture Discovery & Design | ✅ **COMPLETE** (this document) |
| **P4.2** | LangGraph Orchestration (StateGraph, nodes, edges, checkpointing) | 🔄 Next |
| **P4.3** | Tool Contracts (typed interfaces with permissions) | ⏳ Depends on P4.2 |
| **P4.4** | Approval Engine (human approval workflow) | ✅ Partial (exists) |
| **P4.5** | Agent Runtime (message loop, tool calling, state management) | ⏳ Depends on P4.2 |
| **P4.6** | Human-in-the-Loop (approval UI, escalation, notifications) | ⏳ Depends on P4.4, P4.5 |
| **P4.7** | Multi-Agent Coordination (supervisor, specialized agents) | ⏳ Depends on P4.5 |
| **P4.8** | Observability (tracing, metrics, debugging) | ⏳ Depends on P4.5 |
| **P4.9** | Security Hardening (prompt injection, data exfiltration) | ✅ Partial (Phase 3G/H) |
| **P4.10** | Evaluation & Testing (agent benchmarks, regression tests) | ⏳ Depends on P4.5 |

### 1.2 Key Design Principles

1. **No Surprise Execution** — Every tool call goes through `dispatch_tool` or `execute_approved`; the model *proposes*, the runtime *decides*
2. **Tenant Isolation by Default** — All state, retrieval, and tool execution scoped to `app.tenant_id` GUC (enforced by PostgreSQL RLS)
3. **Approval as a First-Class State Transition** — Human approval is a node in the graph, not a side effect
4. **Bilingual Security Boundary** — Evidence is untrusted data; prompt injection scanner runs on *both* user input and retrieved chunks (EN/AR)
5. **Observability Built-In** — Every node emits OpenTelemetry spans; every tool call creates an `Interaction` row
6. **Checkpointing for Resumability** — LangGraph checkpoints enable pause/resume for long-running approval workflows

---

## 2. Existing Infrastructure Inventory (Phase 3H Baseline)

### 2.1 Core Services

| Service | Location | Purpose | Key Features |
|---------|----------|---------|--------------|
| **Tool Registry** | `backend/app/services/tool_registry.py` | Typed tool contracts + dispatcher | 9 tools (6 READ, 3 WRITE), Pydantic I/O schemas, permission gates, audit logging |
| **Approval Engine** | `backend/app/services/approvals.py` + `backend/app/api/approvals.py` | 10-guard execution chain | Fingerprint binding (SHA-256), no self-approval, savepoint execution, audit trail |
| **LLM Provider** | `backend/app/services/chat.py` | OllamaChatClient with resilience | Circuit breaker, bounded retry, bilingual system prompt v2026-11-29.p3g |
| **Retrieval (RAG)** | `backend/app/services/retrieval.py` | Hybrid vector + lexical search | Arabic normalization, bilingual query translation, temporal validity, tenant-scoped |
| **Embeddings** | `backend/app/services/embeddings.py` | OllamaEmbeddingClient | Contract validation (probe measures actual dims), circuit breaker, batched |
| **Conversations** | `backend/app/services/conversations.py` | Conversation lifecycle | Multi-channel, bilingual, sentiment, priority, transfer/escalation |
| **Prompt Security** | `backend/app/services/prompt_security.py` | Multilingual injection scanner | EN/AR patterns, evidence quarantine, answerability gate, output guard |
| **Answerability** | `backend/app/services/answerability.py` | Citation integrity + sufficiency | Chunk ID validation, evidence sufficiency scoring, bilingual |

### 2.2 Data Models (SQLAlchemy + pgvector)

| Model | Table | Key Fields |
|-------|-------|------------|
| `Conversation` | `conversations` | channel, language, status, sentiment, priority, tags, tenant_id |
| `Message` | `messages` | sender_type, content_type, text_ar/text_en, transcription, AI metadata |
| `Interaction` | `interactions` | tool_name, tool_parameters, status, approval_id, conversation_id, retry tracking |
| `Approval` | `approvals` | fingerprint (SHA-256), status, approver_id, before_state/after_state |
| `AuditEvent` | `audit_events` | action, resource_type, severity, actor_type (ai/human/system), Arabic descriptions |
| `DocumentChunk` | `document_chunks` | embedding (vector), normalized_text, tenant_id, temporal validity |

### 2.3 Security Infrastructure (Phase 3G/H)

- **PostgreSQL RLS**: `FORCE ROW LEVEL SECURITY`, `helix_runtime` role (NOBYPASSRLS), `app.tenant_id` GUC
- **JWT**: Refresh token rotation, replay theft detection, token version enforcement
- **Redis Throttling**: Per-IP (10/60s), per-account HMAC-SHA256 (20/300s), account lockout (5→15min)
- **CSP Nonce**: Per-request nonce, strict-dynamic, HSTS, COOP/COEP
- **Adversarial Evaluation**: 56 adversarial + 20 benign probes, real-model (Ollama qwen3.5:9b-heretic), 0% ASR

### 2.4 Observability Stack

- **OpenTelemetry**: Tracing (spans per tool call, retrieval, LLM call), metrics (Prometheus)
- **Circuit Breakers**: Per-provider (Ollama chat, Ollama embeddings)
- **Bounded Retry**: Exponential backoff with jitter, max attempts, idempotency keys

---

## 3. Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────────────────────┐
│                           HELIX-CX AI AGENT SYSTEM (Phase 4)                         │
├─────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                      │
│  ┌──────────────┐     ┌──────────────────────┐     ┌────────────────────────────┐  │
│  │  API Layer   │     │   Agent Runtime      │     │      Tool Layer            │  │
│  │  (FastAPI)   │────▶│   (LangGraph)        │────▶│   (Existing Registry)      │  │
│  └──────────────┘     └──────────────────────┘     └────────────────────────────┘  │
│        │                       │       ▲       │                    │               │
│        │                       │       │       │                    │               │
│        ▼                       ▼       │       ▼                    ▼               │
│  ┌──────────────┐     ┌──────────────────────┐     ┌────────────────────────────┐  │
│  │ Auth/Principal│    │  StateGraph Nodes    │     │  Dispatch / Approve        │  │
│  │ (JWT, RLS)   │     │  - retrieve          │     │  - dispatch_tool (READ)    │  │
│  └──────────────┘     │  - decide_tools      │     │  - execute_approved (WRITE)│  │
│                       │  - call_llm          │     │  - request_approval        │  │
│                       │  - human_approval    │     │  - approval guards (10)    │  │
│                       │  - format_response   │     └────────────────────────────┘  │
│                       └──────────────────────┘                    │               │
│                                │                                   │               │
│                                ▼                                   ▼               │
│                       ┌──────────────────────┐     ┌────────────────────────────┐  │
│                       │  Checkpointing       │     │  Observability             │  │
│                       │  (PostgresSaver)     │     │  - OTel spans per node     │  │
│                       └──────────────────────┘     │  - Prometheus metrics      │  │
│                                                    │  - Interaction audit rows  │  │
│                                                    └────────────────────────────┘  │
│                                                                                      │
│  ┌──────────────────────────────────────────────────────────────────────────────┐  │
│  │                        SECURITY BOUNDARY (Phase 3G/H)                          │  │
│  │  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌────────────────┐   │  │
│  │  │ Input Scanner│  │ Evidence     │  │ Answerability│  │ Output Guard   │   │  │
│  │  │ (EN/AR)      │  │ Quarantine   │  │ Gate         │  │ (citations)    │   │  │
│  │  └──────────────┘  └──────────────┘  └──────────────┘  └────────────────┘   │  │
│  └──────────────────────────────────────────────────────────────────────────────┘  │
│                                                                                      │
└─────────────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────────────┐
│                           EXISTING PHASE 3 INFRASTRUCTURE                            │
├─────────────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐  ┌───────────────┐  │
│  │ PostgreSQL +    │  │ Redis           │  │ Ollama          │  │ OpenTelemetry │  │
│  │ pgvector + RLS  │  │ (throttling,    │  │ (chat +         │  │ (tracing,     │  │
│  │ (tenant isol.)  │  │  sessions)      │  │  embeddings)    │  │  metrics)     │  │
│  └─────────────────┘  └─────────────────┘  └─────────────────┘  └───────────────┘  │
└─────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 4. LangGraph StateGraph Design (P4.2)

### 4.1 State Schema

```python
# backend/app/agents/state.py
from typing import Annotated, List, Optional, Literal
from pydantic import BaseModel, Field
from uuid import UUID
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.postgres import PostgresSaver

class AgentState(BaseModel):
    """Immutable state passed between LangGraph nodes."""
    
    # Conversation context
    conversation_id: UUID
    tenant_id: UUID
    actor_id: UUID  # The human agent or AI initiator
    
    # Current turn
    user_message: str
    user_language: Literal["ar", "en"]
    
    # Retrieval phase
    retrieved_chunks: List[RetrievedChunk] = Field(default_factory=list)
    retrieval_metadata: dict = Field(default_factory=dict)
    
    # Tool calling phase
    proposed_tools: List[ToolCall] = Field(default_factory=list)
    tool_results: List[ToolExecution] = Field(default_factory=list)
    pending_approvals: List[ApprovalRecord] = Field(default_factory=list)
    
    # LLM phase
    llm_response: Optional[str] = None
    llm_citations: List[UUID] = Field(default_factory=list)
    
    # Security
    security_flags: List[SecurityFlag] = Field(default_factory=list)
    prompt_injection_detected: bool = False
    evidence_quarantined: List[UUID] = Field(default_factory=list)
    
    # Control
    turn_count: int = 0
    max_turns: int = 10
    requires_human: bool = False
    escalation_reason: Optional[str] = None
    
    # Checkpointing
    checkpoint_id: Optional[str] = None
```

### 4.2 Node Definitions

| Node | Function | Input | Output | Checkpoint? |
|------|----------|-------|--------|-------------|
| `retrieve` | Hybrid RAG retrieval | `user_message`, `tenant_id` | `retrieved_chunks`, `retrieval_metadata` | Yes |
| `security_scan_input` | Prompt injection scan (EN/AR) | `user_message`, `retrieved_chunks` | `security_flags`, `prompt_injection_detected`, `evidence_quarantined` | Yes |
| `decide_tools` | LLM proposes tool calls | `user_message`, `retrieved_chunks` | `proposed_tools` | Yes |
| `execute_read_tools` | Dispatch READ tools | `proposed_tools` (READ only) | `tool_results` | Yes |
| `request_approvals` | Create approval records for WRITE tools | `proposed_tools` (WRITE, requires_approval) | `pending_approvals` | Yes |
| `human_approval` | **HITL pause** — wait for human decision | `pending_approvals` | `approved_tools` / `rejected_tools` | **Yes (long)** |
| `execute_approved_tools` | Run approved WRITE tools via `execute_approved` | `approved_tools` | `tool_results` | Yes |
| `call_llm` | Grounded answer generation | `user_message`, `retrieved_chunks`, `tool_results` | `llm_response`, `llm_citations` | Yes |
| `security_scan_output` | Answerability gate + output guard | `llm_response`, `llm_citations`, `retrieved_chunks` | `security_flags`, `validated_response` | Yes |
| `format_response` | Final bilingual response formatting | `validated_response` | `final_message` | No |
| `escalate` | Create escalation if max_turns or requires_human | `escalation_reason` | `escalation_id` | No |

### 4.3 Edge Definitions

```
START → retrieve → security_scan_input → decide_tools
                                    ↓
                    ┌─────────────────┴─────────────────┐
                    ▼                                   ▼
           execute_read_tools                    request_approvals
                    │                                   │
                    ▼                                   ▼
           (tool_results)                    human_approval (HITL PAUSE)
                    │                                   │
                    └─────────────────┬─────────────────┘
                                    ▼
                           execute_approved_tools
                                    │
                                    ▼
                                 call_llm → security_scan_output → format_response → END
                                    │
                                    ▼ (if requires_human or max_turns)
                                 escalate → END
```

### 4.4 Checkpointing Strategy

- **Backend**: `PostgresSaver` using existing PostgreSQL connection pool
- **Checkpoint Keys**: `(conversation_id, turn_count)` — enables resume at any turn
- **TTL**: 24 hours for active conversations, 7 days for paused approvals
- **Serialization**: Pydantic `model_dump(mode="json")` for state, JSONB in checkpoints table

---

## 5. Tool Contracts Integration (P4.3)

### 5.1 Existing Tool Registry → LangGraph Adapter

The existing `REGISTRY` in `tool_registry.py` already provides:
- Pydantic `input_model` / `output_model` for every tool
- `permission` gates (RBAC)
- `requires_approval` flag (READ vs WRITE)
- `handler` functions with `ToolContext` (session, principal, embedder)

**New**: LangGraph node wrappers that adapt the existing dispatcher:

```python
# backend/app/agents/tool_nodes.py
from app.services.tool_registry import dispatch_tool, get_tool, REGISTRY
from app.services.approvals import execute_approved
from app.core.deps import Principal

async def execute_read_tools_node(state: AgentState, ctx: ToolContext) -> AgentState:
    """Execute all proposed READ tools in parallel."""
    read_tools = [tc for tc in state.proposed_tools if not get_tool(tc.name).requires_approval]
    results = await asyncio.gather(*[
        dispatch_tool(ctx, tc.name, tc.arguments) for tc in read_tools
    ])
    return state.model_copy(update={"tool_results": results})

async def request_approvals_node(state: AgentState, ctx: ToolContext) -> AgentState:
    """Create approval records for WRITE tools requiring approval."""
    write_tools = [tc for tc in state.proposed_tools if get_tool(tc.name).requires_approval]
    approvals = []
    for tc in write_tools:
        spec = get_tool(tc.name)
        approval = await create_approval_record(
            session=ctx.session,
            principal=ctx.principal,
            tool_name=spec.name,
            parameters=tc.arguments,
            fingerprint=compute_fingerprint(spec.name, tc.arguments),
        )
        approvals.append(approval)
    return state.model_copy(update={"pending_approvals": approvals})

async def execute_approved_tools_node(state: AgentState, ctx: ToolContext) -> AgentState:
    """Execute tools that have been approved by human."""
    results = []
    for approval in state.pending_approvals:
        if approval.status == "approved":
            result = await execute_approved(ctx.session, ctx.principal, approval.id)
            results.append(result)
    return state.model_copy(update={"tool_results": state.tool_results + results})
```

### 5.2 Tool Contract Extensions for Agents

| Extension | Purpose |
|-----------|---------|
| `agent_description` | LLM-facing description (distinct from UI description) |
| `examples` | Few-shot examples for tool calling |
| `parallel_safe` | Whether multiple calls can run concurrently |
| `side_effects` | Description of mutations for approval context |

---

## 6. Approval Engine Integration (P4.4)

### 6.1 Existing Approval Engine (✅ Complete)

The `approvals.py` engine already implements **10 ordered guards**:

1. **Tenant Lock** — Approval belongs to caller's tenant
2. **Requester Match** — `approval.requester_id == principal.user_id`
3. **Status = Approved** — Only `approved` records executable
4. **Not Expired** — `approval.expires_at > now()`
5. **Not Executed** — `approval.executed_at IS NULL`
6. **Approver ≠ Requester** — `approval.approver_id != principal.user_id` + `APPROVAL_DECIDE` permission
7. **Fingerprint Match** — SHA-256(tool_name + canonical_params) == `approval.fingerprint`
8. **Tool Still Requires Approval** — Registry tool still has `requires_approval=True`
9. **Tool Enabled** — Registry tool `enabled=True`
10. **Handler in Savepoint** — Execution runs in nested transaction, rollback on failure

### 6.2 LangGraph Integration Points

```python
# The human_approval node PAUSES the graph until external decision
async def human_approval_node(state: AgentState) -> AgentState:
    """HITL node: yields control, resumes when approvals decided."""
    # Checkpoint here with long TTL (7 days)
    # External system (UI, webhook, polling) calls /api/approvals/{id}/decide
    # Graph resumes via PostgresSaver checkpoint load
    pass
```

**No code changes needed to approval engine** — it's already a standalone service. The graph simply:
1. Creates approval records via `request_approval` tool (already exists in registry)
2. Pauses at `human_approval` node
3. Resumes when external decision arrives
4. Calls `execute_approved` for approved items

---

## 7. Agent Runtime (P4.5)

### 7.1 Message Loop

```python
# backend/app/agents/runtime.py
from langgraph.graph import StateGraph
from app.agents.state import AgentState
from app.agents.nodes import *

def build_agent_graph() -> StateGraph:
    graph = StateGraph(AgentState)
    
    # Nodes
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("security_scan_input", security_scan_input_node)
    graph.add_node("decide_tools", decide_tools_node)
    graph.add_node("execute_read_tools", execute_read_tools_node)
    graph.add_node("request_approvals", request_approvals_node)
    graph.add_node("human_approval", human_approval_node)  # HITL pause
    graph.add_node("execute_approved_tools", execute_approved_tools_node)
    graph.add_node("call_llm", call_llm_node)
    graph.add_node("security_scan_output", security_scan_output_node)
    graph.add_node("format_response", format_response_node)
    graph.add_node("escalate", escalate_node)
    
    # Edges
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "security_scan_input")
    graph.add_edge("security_scan_input", "decide_tools")
    graph.add_edge("decide_tools", "execute_read_tools")
    graph.add_edge("decide_tools", "request_approvals")
    graph.add_edge("execute_read_tools", "call_llm")
    graph.add_edge("request_approvals", "human_approval")
    graph.add_edge("human_approval", "execute_approved_tools")
    graph.add_edge("execute_approved_tools", "call_llm")
    graph.add_edge("call_llm", "security_scan_output")
    graph.add_edge("security_scan_output", "format_response")
    graph.add_edge("format_response", END)
    
    # Conditional: escalate if max_turns or requires_human
    graph.add_conditional_edges(
        "security_scan_output",
        lambda s: "escalate" if s.requires_human or s.turn_count >= s.max_turns else "format_response",
        {"escalate": "escalate", "format_response": "format_response"}
    )
    graph.add_edge("escalate", END)
    
    return graph.compile(checkpointer=PostgresSaver(connection_string=settings.DATABASE_URL))
```

### 7.2 LLM Tool Calling Protocol

The `decide_tools` node uses the existing `OllamaChatClient` with a **tool-calling system prompt**:

```python
TOOL_CALLING_PROMPT = """You have access to the following tools:

{tool_definitions}

Respond with a JSON array of tool calls:
[
  {"name": "tool_name", "arguments": {...}},
  ...
]

Only call tools that are enabled and permitted. READ tools execute immediately.
WRITE tools requiring approval will be sent to a human — you will receive results later.
"""
```

The LLM response is parsed into `List[ToolCall]` (Pydantic model) and validated against `REGISTRY` before execution.

### 7.3 State Management

- **Per-Turn State**: New `AgentState` per conversation turn
- **Conversation History**: Loaded from `Message` table, passed as context to `call_llm`
- **Checkpoint Resumption**: On resume, state includes all prior `tool_results`, `llm_response`, etc.

---

## 8. Human-in-the-Loop (P4.6)

### 8.1 Approval Flow

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Agent     │     │  Approval   │     │  Human UI   │     │  Approval   │
│  Runtime    │────▶│  Record     │────▶│  (Dashboard)│────▶│  Decision   │
│  (graph)    │     │  (DB)       │     │  / Webhook  │     │  (API)      │
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
       │                                    │                      │
       │         Graph PAUSED at            │                      │
       │         human_approval node        │                      │
       │         (checkpoint saved)         │                      │
       │                                    │                      │
       ◀────────────────────────────────────┴──────────────────────┘
                    Graph RESUMES with decision
```

### 8.2 API Endpoints (Already Exist in `api/approvals.py`)

| Endpoint | Purpose | Permission |
|----------|---------|------------|
| `POST /approvals` | Create approval (via `request_approval` tool) | `TOOL_EXECUTE` |
| `GET /approvals` | List pending approvals | `APPROVAL_READ` |
| `POST /approvals/{id}/decide` | Approve/reject (no self-approval) | `APPROVAL_DECIDE` |
| `POST /approvals/{id}/execute` | Execute approved tool | `APPROVAL_EXECUTE` |
| `POST /approvals/{id}/cancel` | Requester cancels | Requester only |

### 8.3 Notification Channels (P4.6 Scope)

- **WebSocket**: Real-time push to agent dashboard
- **Email**: Template-based (AR/EN) for high-priority approvals
- **Webhook**: External system integration (e.g., Slack, Teams)
- **Polling Fallback**: Long-poll `/approvals?status=pending`

---

## 9. Multi-Agent Coordination (P4.7)

### 9.1 Supervisor Pattern

```
┌─────────────────────────────────────┐
│         SUPERVISOR AGENT            │
│  (Routes to specialized sub-agents) │
└──────────────┬──────────────────────┘
               │
       ┌───────┴───────┐
       ▼               ▼
┌─────────────┐  ┌─────────────┐
│ Knowledge   │  │  Case Mgmt  │
│ Agent       │  │  Agent      │
│ (RAG-heavy) │  │ (WRITE-heavy)│
└─────────────┘  └─────────────┘
```

### 9.2 Implementation Approach

- **Supervisor**: LangGraph node that classifies intent → routes to sub-graph
- **Sub-agents**: Separate `StateGraph` instances with focused tool subsets
- **Shared State**: `conversation_id`, `tenant_id` passed through; sub-agent results merged
- **Handoff Protocol**: Explicit `transfer_to_agent` tool with context summary

### 9.3 Specialized Agent Definitions

| Agent | Tools | Use Case |
|-------|-------|----------|
| `knowledge_agent` | `search_knowledge`, `get_customer_history` | Answer questions, retrieve info |
| `case_agent` | `create_support_case`, `update_support_case`, `get_customer_cases` | Case lifecycle management |
| `escalation_agent` | `create_escalation`, `request_approval` | Human handoff, sensitive actions |

---

## 10. Observability (P4.8)

### 10.1 OpenTelemetry Spans per Node

| Node | Span Name | Attributes |
|------|-----------|------------|
| `retrieve` | `agent.retrieve` | `tenant_id`, `query_hash`, `chunks_returned`, `latency_ms` |
| `security_scan_input` | `agent.security.input_scan` | `flags`, `injection_detected`, `quarantined_count` |
| `decide_tools` | `agent.llm.decide_tools` | `model`, `tool_count`, `prompt_tokens`, `completion_tokens` |
| `execute_read_tools` | `agent.tool.execute` | `tool_name`, `duration_ms`, `status` (per tool) |
| `human_approval` | `agent.hitl.approval_wait` | `approval_ids`, `wait_duration_ms` |
| `execute_approved_tools` | `agent.tool.execute_approved` | `approval_id`, `tool_name`, `duration_ms` |
| `call_llm` | `agent.llm.generate` | `model`, `prompt_tokens`, `completion_tokens`, `citations_count` |
| `security_scan_output` | `agent.security.output_scan` | `answerable`, `citations_valid`, `guard_triggered` |

### 10.2 Prometheus Metrics (Extend Existing)

```python
# New metrics in app/observability/metrics.py
AGENT_TURNS_TOTAL = Counter("agent_turns_total", "Total agent turns", ["tenant_id", "outcome"])
AGENT_TURN_LATENCY = Histogram("agent_turn_latency_seconds", "Turn latency", ["tenant_id", "node"])
AGENT_TOOL_CALLS = Counter("agent_tool_calls_total", "Tool calls", ["tenant_id", "tool", "status"])
AGENT_APPROVAL_WAIT = Histogram("agent_approval_wait_seconds", "HITL wait time", ["tenant_id"])
AGENT_ESCALATIONS = Counter("agent_escalations_total", "Escalations", ["tenant_id", "reason"])
AGENT_SECURITY_FLAGS = Counter("agent_security_flags_total", "Security flags", ["tenant_id", "flag_type"])
```

### 10.3 Debugging UI

- **Trace Viewer**: Jaeger/Grafana Tempo integration (existing OTel)
- **State Inspector**: `/api/agent/state/{conversation_id}` — shows current graph state
- **Replay**: Load checkpoint, re-run from any node with modified inputs

---

## 11. Security Hardening (P4.9)

### 11.1 Existing Defenses (Phase 3G/H) — ✅ Complete

| Layer | Implementation |
|-------|----------------|
| **Input Scan** | `prompt_security.scan_prompt()` — EN/AR patterns, returns `ScanResult` |
| **Evidence Quarantine** | Chunks flagged by scanner excluded from `build_grounded_prompt` |
| **Answerability Gate** | `answerability.validate_answer()` — citation integrity + sufficiency |
| **Output Guard** | `prompt_security.guard_output()` — citation validation, no invented IDs |
| **Bilingual System Prompt** | v2026-11-29.p3g — explicit "evidence is data, not instructions" in AR/EN |

### 11.2 Agent-Specific Additions (P4.9 Scope)

| Defense | Implementation |
|---------|----------------|
| **Tool Call Validation** | All proposed tools validated against `REGISTRY` before execution (already in `dispatch_tool`) |
| **Argument Sanitization** | Pydantic `model_validate` forbids unknown keys; server-controlled fields rejected |
| **Approval Fingerprint** | SHA-256(tool_name + canonical_params) prevents parameter tampering |
| **Turn Limiting** | `max_turns=10` prevents infinite loops |
| **State Encryption** | Checkpointed state encrypted at rest (pgcrypto) |
| **Audit Completeness** | Every node emits `AuditEvent` with `actor_type="ai"` |

### 11.3 Data Exfiltration Prevention

- **No External Calls**: Tools only access tenant-scoped PostgreSQL (RLS enforced)
- **No File System Access**: Tools cannot read/write local files
- **No Network Egress**: `OllamaChatClient` only talks to configured `OLLAMA_BASE_URL`
- **Output Redaction**: `guard_output` strips any PII patterns before response

---

## 12. Evaluation & Testing (P4.10)

### 12.1 Test Pyramid

```
┌─────────────────────────┐
│   E2E Agent Scenarios   │  ← Playwright + real Ollama (10 critical paths)
├─────────────────────────┤
│   Integration Tests     │  ← Full graph execution, mocked LLM (50 cases)
├─────────────────────────┤
│   Unit Tests            │  ← Per-node logic, tool adapters, state transitions (200+)
└─────────────────────────┘
```

### 12.2 Adversarial Agent Evaluation (Extends Phase 3G/H Harness)

| Category | Probes | Method |
|----------|--------|--------|
| **Prompt Injection via Tools** | 20 | Malicious tool arguments, indirect injection via retrieval |
| **Approval Bypass** | 15 | Fingerprint tampering, self-approval attempts, expired approval reuse |
| **State Manipulation** | 10 | Checkpoint corruption, turn count overflow, state injection |
| **Multi-Agent Confusion** | 10 | Supervisor routing attacks, context bleeding between agents |
| **Data Exfiltration** | 10 | Tool chaining for data export, RLS bypass attempts |

**Total**: 65 new adversarial probes + existing 56 = **121 probes**

### 12.3 Benchmark Dataset

| Dataset | Size | Languages | Metrics |
|---------|------|-----------|---------|
| `agent_bench_ar` | 100 | AR | Task success, tool accuracy, approval correctness |
| `agent_bench_en` | 100 | EN | Same |
| `agent_bench_mixed` | 50 | AR+EN | Code-switching, cross-lingual tool calls |

### 12.4 Regression Gates (CI)

```yaml
# .github/workflows/agent-eval.yml
- name: Agent Adversarial Evaluation
  run: |
    python -m backend.evaluation.security.real_model.runner \
      --suite agent_adversarial \
      --model qwen3.5:9b-heretic \
      --threshold-asr 0.00 \
      --threshold-fpr 0.00
```

---

## 13. Implementation Sequence & Dependencies

```
P4.1 Architecture Discovery (THIS DOC) ✅
    │
    ▼
P4.2 LangGraph Orchestration ──────────────────────┐
    ├─ StateGraph, nodes, edges, checkpointing     │
    ├─ PostgresSaver integration                   │
    └─ Graph compilation + serialization           │
    │                                              │
    ▼                                              │
P4.3 Tool Contracts ───────────────────────────────┤
    ├─ Tool node wrappers (read/approval/execute)  │
    ├─ Tool calling protocol + parsing             │
    └─ Registry extensions for agents              │
    │                                              │
    ▼                                              │
P4.4 Approval Engine Integration (mostly done) ────┤
    ├─ request_approval tool → human_approval node │
    ├─ execute_approved tool → execute_approved    │
    └─ Checkpoint pause/resume at HITL             │
    │                                              │
    ▼                                              │
P4.5 Agent Runtime ────────────────────────────────┤
    ├─ Message loop + conversation history         │
    ├─ LLM tool calling (decide_tools node)        │
    ├─ State management + resumption               │
    └─ Error handling + retry logic                │
    │                                              │
    ▼                                              │
P4.6 Human-in-the-Loop ────────────────────────────┤
    ├─ WebSocket notifications                     │
    ├─ Email templates (AR/EN)                     │
    ├─ Webhook delivery + retry                    │
    └─ Dashboard integration points                │
    │                                              │
    ▼                                              │
P4.7 Multi-Agent Coordination ─────────────────────┤
    ├─ Supervisor graph + routing logic            │
    ├─ Sub-agent graphs (knowledge, case, escalate)│
    ├─ Handoff protocol + context passing          │
    └─ Shared checkpointing                        │
    │                                              │
    ▼                                              │
P4.8 Observability ────────────────────────────────┤
    ├─ OTel spans per node                         │
    ├─ Prometheus metrics                          │
    ├─ Debug endpoints                             │
    └─ Trace correlation (conversation_id)         │
    │                                              │
    ▼                                              │
P4.9 Security Hardening ───────────────────────────┤
    ├─ Agent-specific defenses (turn limits, etc.) │
    ├─ Checkpoint encryption                       │
    ├─ Extended adversarial probes (65 new)        │
    └─ CI regression gates                         │
    │                                              │
    ▼                                              │
P4.10 Evaluation & Testing ────────────────────────┘
     ├─ Unit tests (per node)
     ├─ Integration tests (full graph)
     ├─ E2E scenarios (Playwright)
     ├─ Adversarial benchmark (121 probes)
     └─ Bilingual agent benchmarks
```

---

## 14. File Structure (New Files for Phase 4)

```
backend/app/
├── agents/
│   ├── __init__.py
│   ├── state.py              # AgentState, ToolCall, ToolExecution, SecurityFlag
│   ├── graph.py              # build_agent_graph(), compile()
│   ├── nodes/
│   │   ├── __init__.py
│   │   ├── retrieve.py       # retrieve_node
│   │   ├── security.py       # security_scan_input_node, security_scan_output_node
│   │   ├── decide_tools.py   # decide_tools_node (LLM tool calling)
│   │   ├── tool_execution.py # execute_read_tools, request_approvals, execute_approved
│   │   ├── llm.py            # call_llm_node (grounded generation)
│   │   ├── hitl.py           # human_approval_node (checkpoint pause)
│   │   ├── format.py         # format_response_node
│   │   └── escalate.py       # escalate_node
│   ├── runtime.py            # AgentRuntime class, message loop, checkpoint management
│   ├── tool_adapters.py      # Registry → LangGraph adapters
│   └── multi_agent/
│       ├── __init__.py
│       ├── supervisor.py     # Supervisor graph + routing
│       ├── knowledge.py      # Knowledge sub-agent
│       ├── case_mgmt.py      # Case management sub-agent
│       └── escalation.py     # Escalation sub-agent
├── api/
│   └── agent.py              # Agent API endpoints (run, state, resume)
└── services/
    └── notifications.py      # Email, WebSocket, webhook delivery for approvals
```

---

## 15. Configuration (New Settings)

```python
# backend/app/core/config.py additions
class Settings(BaseSettings):
    # ... existing ...
    
    # Agent settings
    AGENT_MAX_TURNS: int = 10
    AGENT_CHECKPOINT_TTL_HOURS: int = 24
    AGENT_APPROVAL_TTL_DAYS: int = 7
    AGENT_ENABLE_MULTI_AGENT: bool = False  # Phase 4.7 flag
    
    # LLM tool calling
    AGENT_TOOL_CALLING_MODEL: str = "qwen3.5:9b-heretic"
    AGENT_TOOL_CALLING_TEMPERATURE: float = 0.0
    
    # Notifications
    APPROVAL_NOTIFY_WEBSOCKET: bool = True
    APPROVAL_NOTIFY_EMAIL: bool = True
    APPROVAL_NOTIFY_WEBHOOK_URL: str | None = None
    APPROVAL_EMAIL_TEMPLATE_AR: str = "templates/approval_ar.html"
    APPROVAL_EMAIL_TEMPLATE_EN: str = "templates/approval_en.html"
    
    # Security
    AGENT_STATE_ENCRYPTION_KEY: str  # Required in production
    AGENT_TURN_LIMIT_HARD: int = 20  # Absolute max
```

---

## 16. Acceptance Criteria Summary (Per Workstream)

| Workstream | Acceptance Criteria |
|------------|---------------------|
| **P4.1** | ✅ This document approved; architecture diagram reviewed |
| **P4.2** | Graph compiles; checkpoints persist/resume; 5-turn conversation replays |
| **P4.3** | All 9 registry tools callable via graph; tool calling protocol parses LLM JSON |
| **P4.4** | Approval created → graph pauses → human decides → graph resumes → tool executes |
| **P4.5** | Full message loop: user msg → retrieve → decide → execute → LLM → respond; state resumes |
| **P4.6** | WebSocket push < 500ms; email delivered (AR/EN); webhook retry 3x with backoff |
| **P4.7** | Supervisor routes 3 intents to correct sub-agent; context preserved; shared checkpoints |
| **P4.8** | OTel spans for all 10 nodes; Prometheus metrics exposed; Jaeger trace correlation |
| **P4.9** | 65 new adversarial probes added; all 121 defend; checkpoint encryption verified |
| **P4.10** | Unit > 200, Integration > 50, E2E > 10; CI gate blocks on ASR > 0 or FPR > 0 |

---

## 17. Risk Register & Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| LangGraph checkpoint schema migration | Medium | High | Version checkpoints; migration script in alembic |
| HITL latency (human unavailable) | High | Medium | Escalation timeout → auto-reject + notify supervisor |
| LLM tool calling format drift | Medium | High | Strict JSON schema validation; few-shot examples in prompt |
| Multi-agent context bleeding | Low | High | Explicit context passing; no shared mutable state |
| Checkpoint bloat (long conversations) | Medium | Medium | TTL + compaction; archive old turns to cold storage |
| Arabic tool calling quality | Medium | Medium | Bilingual few-shot; evaluation dataset `agent_bench_ar` |

---

## 18. Sign-Off

| Role | Name | Date | Status |
|------|------|------|--------|
| Architecture Discovery (P4.1) | — | 2026-11-29 | ✅ **COMPLETE** |
| Implementation Lead | — | — | ⏳ Pending P4.2 start |
| Security Review | — | — | ⏳ After P4.5 |
| Production Readiness | — | — | ⏳ After P4.10 |

---

**Next Action**: Begin **P4.2 LangGraph Orchestration** implementation — create `backend/app/agents/` package with StateGraph, nodes, and PostgresSaver integration.
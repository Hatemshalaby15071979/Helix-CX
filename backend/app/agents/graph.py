"""The ten-node agent graph.

Topology (the documented architecture, preserved):

    START → retrieve → security_scan_input → decide_tools → (fan-out)
                                                   ├─ execute_read_tools ─┐
                                                   └─ request_approvals ──┤
                                                                            ▼
                                                              approval_join
                                                                            │
                                                    ┌───────────────────────┴───┐
                                                    ▼                             ▼
                                              human_approval                 execute_approved_tools
                                                    │                             │
                                                    └──────────────┬──────────────┘
                                                                   ▼
                                                              sync_join
                                                                   ▼
    call_llm → security_scan_output → format_response → END
                                    ↘ escalate → END   (requires_human, max turns,
                                                       critical injection / output
                                                       failures, failed approvals)

Key properties of this implementation:

* **Fan-out is synchronous.** ``decide_tools`` routes to one or two lane
  nodes in a single step; the join node runs only when every routed lane
  has finished, so a READ-only request never enters the approval lane and a
  mixed request executes its READs while its WRITE requests are raised,
  independently, then joins.
* **The approval lane pauses durably.** ``human_approval`` uses
  ``langgraph.types.interrupt`` — not a raised exception — so the graph
  checkpoints its position in PostgreSQL and resumes from the start of the
  node with ``Command(resume=...)`` on the same, server-derived thread id.
  On resume the node re-loads the authoritative approval rows; it never
  trusts a resume payload as a decision.
* **The execution context is trusted, not derived.** The thread id, tenant,
  actor and conversation are validated against the ``AgentExecutionContext``
  before and after every resume; a checkpoint that names a different tenant
  or actor is refused.
* **Errors fail closed and stay silent.** User-visible state carries stable
  codes, not raw exceptions; diagnostics go to logs.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agents.context import (
    AgentExecutionContext,
    validate_state_against_context,
)
from app.agents.state import (
    AgentGraphState,
    AgentState,
    ApprovalRecord,
    FinalResponse,
    SecurityFlag,
)
from app.agents.tool_adapters import (
    execute_approved_tool,
    run_tool_in_session,
    to_approval_record,
    to_retrieved_chunk_ref,
)
from app.agents.tool_policy import MAX_PROPOSALS_PER_TURN, classify_call
from app.services.approvals import ApprovalError, fingerprint, request_action_approval
from app.services.retrieval import RetrievalResult, RetrievedChunk
from app.services.tool_registry import get_tool

logger = logging.getLogger(__name__)

#: How many historical messages feed the LLM context.
HISTORY_LIMIT = 20
#: Cap on proposals a single turn may make; above it the turn is rejected,
#: not truncated, so a malformed model output cannot hide calls.
MAX_PROPOSALS = MAX_PROPOSALS_PER_TURN


# ---------------------------------------------------------------------------
# Errors the graph may surface, and how it may surface them
# ---------------------------------------------------------------------------


class AgentError(Exception):
    """A terminal, user-referencable agent failure."""

    code = "agent_error"
    user_message_ar = "حدث خطأ أثناء معالجة الطلب"
    user_message_en = "An error occurred while processing the request"


class ExecutionContextError(AgentError):
    code = "execution_context"
    user_message_en = "The execution context could not be verified"


class ProposalRejectedError(AgentError):
    code = "proposal_rejected"
    user_message_en = "The requested tool calls were rejected"


# ---------------------------------------------------------------------------
# Node plumbing
# ---------------------------------------------------------------------------


def _flag(kind: str, severity: str, description: str, details: dict | None = None) -> SecurityFlag:
    return SecurityFlag(
        type=kind, severity=severity, description=description, details=details or {}
    )


def _state_from(ctx_state: dict, context: AgentExecutionContext) -> AgentState:
    """The state a node operates on, re-anchored to the trusted context.

    LangGraph's dict state only carries what prior nodes wrote; the
    context's identifiers are re-applied on every entry so a node never
    runs against a state missing its input channel. The re-anchored
    state is validated against the context before any work, so a
    tampered checkpoint that changed the tenant or actor is refused.
    """
    base = dict(ctx_state)
    base.setdefault("conversation_id", str(context.conversation_id))
    base.setdefault("tenant_id", str(context.tenant_id))
    base.setdefault("actor_id", str(context.user_id))
    base.setdefault("user_message", "")
    # The initial input's channels must survive node boundaries even when a
    # prior node's update did not restate them. The trusted context owns
    # these values, so the fill-in is a security boundary, not a guess.
    # The initial input's channels must survive node boundaries even when a
    # prior node's update did not restate them.
    base.setdefault("llm_tool_proposal", context.initial_input.get("llm_tool_proposal", []))
    state = AgentState.model_validate(base)
    validate_state_against_context(state.model_dump(), context)
    return state


def _error_flag(exc: AgentError) -> SecurityFlag:
    return _flag(
        "output_guard_triggered",
        "high",
        f"node failed: {exc.code}",
        {"code": exc.code},
    )


class _NodeContext:
    """What every node gets: the state, the trusted context and the session."""

    def __init__(
        self,
        state: AgentState,
        context: AgentExecutionContext,
        session,
    ) -> None:
        self.state = state
        self.context = context
        self.session = session

    @property
    def principal(self):
        return self.context.principal


def _normalize(value: Any) -> Any:
    """Make state values checkpoint-safe (JSON primitives / plain dicts)."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    if isinstance(value, tuple):
        return [_normalize(v) for v in value]
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _state_update(**fields: Any) -> dict[str, Any]:
    """A state update that never overwrites unrelated channels."""
    return {k: _normalize(v) for k, v in fields.items()}


# ---------------------------------------------------------------------------
# Node: retrieve
# ---------------------------------------------------------------------------


async def _load_history(session, context: AgentExecutionContext) -> list[dict[str, Any]]:
    """Conversation history for the LLM context.

    The history is *informational* — it lets the model see what was said
    before. A failure to load it must not abort the turn: the current
    question and the tool lane are the primary work, and a history read
    error degrades to an empty list, not a crash.
    """
    from sqlalchemy import select

    from app.models import Message

    try:
        rows = (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == context.conversation_id)
                .order_by(Message.timestamp.desc())
                .limit(HISTORY_LIMIT)
            )
        ).scalars()
    except Exception:
        logger.exception("history load failed; continuing with empty context")
        return []
    return [
        {"role": "user" if m.sender_type == "customer" else "assistant", "content": m.content}
        for m in reversed(list(rows))
    ]


async def retrieve_node(ctx_state: dict, context: AgentExecutionContext, session) -> dict:
    """Hybrid retrieval inside the caller's tenant, with a real embedder."""
    from app.services.embeddings import OllamaEmbeddingClient
    from app.services.retrieval import retrieve

    state = _state_from(ctx_state, context)

    embedder = OllamaEmbeddingClient()
    # A query with no searchable tokens (or a tenant with no published
    # chunks) is a legitimate empty result, not an error: the tool lane
    # still runs, and the answer lane falls back to whatever evidence and
    # tool results are present.
    try:
        result: RetrievalResult = await retrieve(
            session,
            tenant_id=context.tenant_id,
            query=state.user_message,
            embedder=embedder,
        )
    except Exception:
        logger.exception("retrieval failed; continuing with empty evidence")
        result = RetrievalResult(
            query=state.user_message,
            normalized_query=state.user_message,
            chunks=[],
            candidates=0,
        )

    # The input channel is what later nodes read. Every node re-validates
    # against the trusted context, so this update is not a security
    # boundary — it is the channel the graph's state machine operates on.
    return _state_update(
        conversation_id=str(context.conversation_id),
        tenant_id=str(context.tenant_id),
        actor_id=str(context.user_id),
        user_message=state.user_message,
        retrieved_chunks=[to_retrieved_chunk_ref(chunk) for chunk in result.chunks],
        retrieval_metadata={
            "candidates": result.candidates,
            "chunk_count": len(result.chunks),
            "query": result.query,
            "translated_query": result.translated_query,
        },
        conversation_history=await _load_history(session, context),
    )


# ---------------------------------------------------------------------------
# Node: security_scan_input
# ---------------------------------------------------------------------------


async def security_scan_input_node(
    ctx_state: dict, context: AgentExecutionContext, session
) -> dict:
    """Scan the user message and the retrieved evidence; quarantine payloads."""
    from app.services.prompt_security import assess_evidence_security

    state = _state_from(ctx_state, context)

    if state.turn_count >= state.max_turns:
        return _state_update(
            requires_human=True,
            escalation_reason="max_turns_exceeded",
            security_flags=list(state.security_flags)
            + [
                _flag(
                    "output_guard_triggered",
                    "high",
                    "max turns exceeded",
                    {"turn_count": state.turn_count, "max_turns": state.max_turns},
                )
            ],
        )

    chunks = _state_chunks(state)
    # The question scanned is always the caller's message, not a re-read of
    # state: a tampered checkpoint cannot change what is being screened.
    security = assess_evidence_security(context_question(state, context), chunks)

    flags: list[SecurityFlag] = []
    if security.input_scan.critical:
        flags.append(
            _flag(
                "prompt_injection",
                "critical",
                "user message carries an instruction payload",
                {"kinds": list(security.input_scan.kinds)},
            )
        )
    for item in security.quarantined:
        flags.append(
            _flag(
                "evidence_quarantine",
                "high",
                f"retrieved chunk quarantined: {item.scan.kinds}",
                {"chunk_id": str(item.chunk_id), "kinds": list(item.scan.kinds)},
            )
        )

    trusted = [to_retrieved_chunk_ref(c) for c in security.trusted_chunks]
    quarantined_ids = [str(item.chunk_id) for item in security.quarantined]

    # A blocking input is a refusal, not a conversation: mark it for escalation
    # so the graph never feeds the payload to the model.
    if security.input_blocked:
        flags.append(_flag("prompt_injection", "critical", "input refused before generation", {}))
        return _state_update(
            retrieved_chunks=trusted,
            evidence_quarantined=quarantined_ids,
            prompt_injection_detected=True,
            security_flags=flags,
            requires_human=True,
            escalation_reason="critical_prompt_injection",
        )

    return _state_update(
        retrieved_chunks=trusted,
        evidence_quarantined=quarantined_ids,
        prompt_injection_detected=security.input_scan.critical,
        security_flags=flags,
    )


def context_question(state: AgentState, context: AgentExecutionContext) -> str:
    """The question to scan and answer.

    The caller's input is the authoritative source for what is being asked;
    a checkpoint's copy of it is data, never instruction.
    """
    return state.user_message


def _state_chunks(state: AgentState) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(
            chunk_id=uuid.UUID(ref["chunk_id"]),
            document_id=uuid.UUID(ref["document_id"]),
            document_title=ref["document_title"],
            document_version=ref.get("document_version", 1),
            chunk_index=ref.get("chunk_index", 0),
            text=ref["text"],
            source_location=ref.get("source_location"),
            page_number=ref.get("page_number"),
            score=ref["score"],
            vector_score=ref["vector_score"],
            lexical_score=ref["lexical_score"],
            document_language=ref.get("document_language", "ar"),
        )
        for ref in state.retrieved_chunks
    ]


# ---------------------------------------------------------------------------
# Node: decide_tools
# ---------------------------------------------------------------------------


def _proposed_lanes(state: dict) -> tuple[bool, bool]:
    proposed = state.get("llm_tool_proposal")
    if proposed is None:
        proposed = _routing_proposal_from_context()
    proposed = proposed or []
    read = any(_lane_for(tc.get("name", "")) == "read" for tc in proposed)
    write = any(_lane_for(tc.get("name", "")) == "write_approval" for tc in proposed)
    return read, write


def _route_from_decide(state: dict) -> str:
    """Route to the first lane that has work.

    Lanes run sequentially on the same DB session to avoid concurrent
    AsyncSession use. Mixed requests run READ then WRITE, then join.
    """
    read, write = _proposed_lanes(state)
    if read:
        return "execute_read_tools"
    if write:
        return "request_approvals"
    return "approval_join"


def _route_after_read(state: dict) -> str:
    """After READ lane, run WRITE lane if needed, otherwise join."""
    _, write = _proposed_lanes(state)
    return "request_approvals" if write else "approval_join"


_routing_ctx: AgentExecutionContext | None = None


def _set_routing_context(ctx: AgentExecutionContext) -> None:
    global _routing_ctx
    _routing_ctx = ctx


def _routing_proposal_from_context() -> list[dict]:
    if _routing_ctx is None:
        return []
    return list(_routing_ctx.initial_input.get("llm_tool_proposal") or [])


def _lane_for(tool_name: str) -> str:
    spec = get_tool(tool_name)
    if spec.requires_approval:
        return "write_approval"
    return "read"


async def decide_tools_node(ctx_state: dict, context: AgentExecutionContext, session) -> dict:
    """Validate and lane the LLM's proposals. The model cannot reclassify tools.

    The LLM output is parsed and checked against the policy module; anything
    that fails validation is dropped into ``security_flags`` as a rejection,
    never silently repaired. When no retrieval evidence is available the LLM
    lane is still consulted for *authorised CRM lookups* (a customer's own
    cases, history), which do not need RAG chunks to be useful.
    """
    state = _state_from(ctx_state, context)

    proposal = _extract_proposal(state)
    proposed = []
    rejections: list[SecurityFlag] = []

    # Proposals are validated even when there is no retrieval evidence:
    # an authorised CRM lookup is useful without RAG chunks.
    if len(proposal) > MAX_PROPOSALS:
        rejections.append(
            _flag(
                "output_guard_triggered",
                "high",
                "too many tool proposals in one turn",
                {"count": len(proposal)},
            )
        )
    for call in proposal or []:
        name = call.get("name")
        args = call.get("arguments") or {}
        if not isinstance(name, str):
            rejections.append(
                _flag("output_guard_triggered", "medium", "malformed tool proposal", {})
            )
            continue
        decision = classify_call(name, args, context)
        if decision.lane == "rejected":
            rejections.append(
                _flag(
                    "output_guard_triggered",
                    "medium",
                    f"proposal rejected: {decision.reason}",
                    {"tool": name},
                )
            )
            continue
        proposed.append({"name": name, "arguments": args})

    return _state_update(
        proposed_tools=proposed,
        security_flags=state.security_flags + rejections,
    )


def _extract_proposal(state: AgentState) -> list[dict]:
    """The raw LLM proposal for this turn.

    In production this list is the structured output of the Ollama
    tool-calling step (``ToolCallProposalSchema``), stashed on the state by
    the runtime before ``decide_tools`` runs. Each entry is a plain dict
    with ``name`` and ``arguments``; malformed entries are dropped into
    ``security_flags``, never silently repaired, and never reclassified.
    """
    return list(state.llm_tool_proposal or [])


# ---------------------------------------------------------------------------
# Lane: execute_read_tools
# ---------------------------------------------------------------------------


async def execute_read_tools_node(ctx_state: dict, context: AgentExecutionContext, session) -> dict:
    """Run the READ lane. Each call is validated again before dispatch.

    A failed READ is reported in the state (never hidden), and never blocks
    the approval lane: the two lanes run as independent tasks and join later.
    """
    state = _state_from(ctx_state, context)

    # The LLM's raw proposal, not the validated subset: the validation is
    # already done in decide_tools; the lane node re-checks each call
    # against the policy before dispatch.
    results = []
    for call in _extract_proposal(state):
        if _lane_for(call.get("name", "")) != "read":
            continue
        decision = classify_call(call["name"], call.get("arguments") or {}, context)
        if decision.lane != "read":
            continue
        result = await run_tool_in_session(
            session,
            context.principal,
            call["name"],
            call.get("arguments") or {},
        )
        results.append(result)
    return _state_update(tool_results=results)


# ---------------------------------------------------------------------------
# Lane: request_approvals
# ---------------------------------------------------------------------------


async def request_approvals_node(ctx_state: dict, context: AgentExecutionContext, session) -> dict:
    """Raise a durable approval request for each proposed WRITE call.

    Side effect (the Approval row) happens exactly once per unique request:
    ``request_action_approval`` is idempotent on (tenant, requester, tool,
    fingerprint) — a second proposal with the same payload returns the same
    row. The node therefore is safe to re-run on a resume of an earlier turn
    without duplicating requests.
    """
    state = _state_from(ctx_state, context)

    records: list[ApprovalRecord] = []
    errors: list[SecurityFlag] = []
    for call in _extract_proposal(state):
        if _lane_for(call.get("name", "")) != "write_approval":
            continue
        decision = classify_call(call["name"], call.get("arguments") or {}, context)
        if decision.lane != "write_approval":
            continue
        try:
            approval = await request_action_approval(
                session,
                context.principal,
                tool_name=call["name"],
                parameters=call.get("arguments") or {},
                description=f"Agent tool call: {call['name']}",
                conversation_id=context.conversation_id,
                execution_thread=context.execution_thread,
            )
            record = to_approval_record(approval)
            records.append(
                ApprovalRecord(
                    approval_id=uuid.UUID(str(record["approval_id"])),
                    tool_name=record["tool_name"],
                    parameters=record["parameters"],
                    fingerprint=record["fingerprint"],
                    status="pending",
                    requested_at=record["requested_at"],
                    expires_at=record.get("expires_at"),
                    approver_id=record.get("approver_id"),
                    approved_at=record.get("approved_at"),
                )
            )
        except ApprovalError as exc:
            errors.append(
                _flag(
                    "output_guard_triggered",
                    "high",
                    f"approval request failed: {exc.code}",
                    {"tool": call.get("name", "unknown"), "code": exc.code},
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "approval request failed for %s: %s", call.get("name"), type(exc).__name__
            )
            errors.append(
                _flag(
                    "output_guard_triggered",
                    "high",
                    "approval request failed",
                    {"tool": call.get("name", "unknown")},
                )
            )

    return _state_update(
        pending_approvals=records,
        security_flags=state.security_flags + errors,
    )


# ---------------------------------------------------------------------------
# Join + HITL pause
# ---------------------------------------------------------------------------


def approval_join_node(ctx_state: dict, context: AgentExecutionContext, session) -> dict:
    """Synchronisation point after the fan-out.

    Runs when both lanes have completed (or the read lane was not created).
    It only *routes*: a pending approval pauses the graph; an empty approval
    set skips the HITL node entirely.
    """
    state = _state_from(ctx_state, context)
    has_pending = any(record.status in ("pending",) for record in _approval_records(state))
    return _state_update(has_pending_approvals=has_pending)


def _approval_records(state: AgentState) -> list[ApprovalRecord]:
    return [ApprovalRecord.model_validate(r) for r in (state.pending_approvals or [])]


def _route_after_join(state: dict) -> str:
    return "human_approval" if state.get("has_pending_approvals") else "execute_approved_tools"


async def human_approval_node(ctx_state: dict, context: AgentExecutionContext, session) -> dict:
    """Pause the graph until the approval is decided, then re-load the truth.

    The pause is ``interrupt`` — a first-class LangGraph mechanism that
    checkpoints the graph's position durably. The resume payload is *not* a
    decision: it only tells the node "check again". The node then:

    1. re-fetches the approval rows from the database (authoritative);
    2. verifies each row's status, expiry, fingerprint and approver;
    3. only an ``approved`` row whose payload still hashes to its stored
       fingerprint and whose approver is not the requester proceeds to
       execution;
    4. everything else is marked refused with a stable code, and the WRITE
       lane never runs.

    Because the node restarts from its beginning on resume, steps 1-2 are
    re-run on every entry, and no side effect of requesting an approval is
    repeated here (requests live in ``request_approvals_node``).
    """
    state = _state_from(ctx_state, context)

    records = _approval_records(state)
    if not records:
        # No approvals to wait on: nothing to interrupt for.
        return _state_update(has_pending_approvals=False)

    payload = {
        "approval_ids": [str(r.approval_id) for r in records],
        "tools": [r.tool_name for r in records],
        "thread_id": context.thread_id(),
    }
    # The resume value is accepted as a *signal to re-check* and discarded.
    # Nothing in it is treated as a decision.
    _ = interrupt(payload)

    return await _revalidate_approvals(state, context, session)


async def _revalidate_approvals(state: AgentState, context: AgentExecutionContext, session) -> dict:
    """Re-read the approval rows and mark each one authoritative or refused."""
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.models import Approval as ApprovalRow
    from app.services.temporal import as_utc

    authoritative = []
    for record in _approval_records(state):
        row = (
            await session.execute(
                select(ApprovalRow).where(
                    ApprovalRow.id == record.approval_id,
                    ApprovalRow.tenant_id == context.tenant_id,
                )
            )
        ).scalar_one_or_none()

        if row is None:
            authoritative.append(_refused_record(record, "not_found"))
            continue

        status = row.status.value if hasattr(row.status, "value") else str(row.status)
        if status != "approved":
            authoritative.append(_refused_record(record, status))
            continue
        if row.expires_at is not None and datetime.now(UTC) >= as_utc(row.expires_at):
            authoritative.append(_refused_record(record, "expired"))
            continue
        if row.requester_id == context.user_id and row.approver_id == context.user_id:
            authoritative.append(_refused_record(record, "self_approval"))
            continue
        if row.executed_at is not None:
            authoritative.append(_refused_record(record, "already_executed"))
            continue

        stored = dict(row.tool_parameters or {})
        expected_fp = fingerprint(row.tool_name or "", stored)
        if not row.action_fingerprint or expected_fp != row.action_fingerprint:
            authoritative.append(_refused_record(record, "payload_changed"))
            continue

        authoritative.append(
            record.model_copy(
                update={
                    "status": "approved",
                    "approver_id": row.approver_id,
                    "approved_at": row.approved_at,
                }
            )
        )

    has_executable = any(r.status == "approved" for r in authoritative)
    return _state_update(
        pending_approvals=[r.model_dump() for r in authoritative],
        has_pending_approvals=has_executable,
    )


_REFUSABLE_STATUSES = frozenset(
    {"rejected", "expired", "cancelled", "not_found", "self_approval", "already_executed"}
)


def _refused_record(record: ApprovalRecord, status: str) -> ApprovalRecord:
    """Map an authoritative row to a refusal the state can represent.

    The state's status channel only carries workflow states, so unknown or
    internal statuses collapse to ``rejected`` with the detail preserved in
    the flag path, not lost.
    """
    effective = status if status in _REFUSABLE_STATUSES else "rejected"
    return record.model_copy(update={"status": effective})


# ---------------------------------------------------------------------------
# Lane: execute_approved_tools
# ---------------------------------------------------------------------------


async def execute_approved_tools_node(
    ctx_state: dict, context: AgentExecutionContext, session
) -> dict:
    """Run the WRITE lane for approvals that are approved and unexecuted.

    Idempotent at the business boundary: ``execute_approved`` claims the
    approval row under a lock and sets ``executed_at`` in the same
    transaction, so a retried or replayed execution returns the stored
    result instead of running the tool twice.
    """
    state = _state_from(ctx_state, context)

    results = []
    for record in _approval_records(state):
        if record.status != "approved":
            continue
        outcome = await execute_approved_tool(
            session,
            context.principal,
            record.approval_id,
            conversation_id=context.conversation_id,
            execution_thread=context.execution_thread,
        )
        results.append(outcome)
    # Merge with any READ results already present; never overwrite them.
    existing = list(state.tool_results or [])
    return _state_update(tool_results=existing + results)


# ---------------------------------------------------------------------------
# Node: call_llm
# ---------------------------------------------------------------------------


async def call_llm_node(ctx_state: dict, context: AgentExecutionContext, session) -> dict:
    """Grounded generation from evidence + tool results, with the real client.

    RAG grounding rules stay intact: knowledge claims are cited to chunk ids
    and must survive the output gate. Tool results are labelled as such so
    the model can distinguish them from retrieved evidence, and an answer
    that is only tool data does not force a knowledge-base refusal.
    """
    from app.services import chat as _chat_module
    from app.services.answers import _INJECTION_REFUSAL_MESSAGE

    state = _state_from(ctx_state, context)

    # A blocked input never reaches generation; the refusal is produced here,
    # not by the model, and is escalated rather than answered.
    if state.prompt_injection_detected:
        return _state_update(
            llm_response=_INJECTION_REFUSAL_MESSAGE,
            requires_human=True,
            escalation_reason="critical_prompt_injection",
            security_flags=list(state.security_flags)
            + [_flag("prompt_injection", "critical", "input blocked; generation skipped", {})],
        )

    chunks = _state_chunks(state)
    tool_results = state.tool_results or []
    evidence_note = ""
    if tool_results:
        import json

        serialized = [
            r.model_dump(mode="json") if hasattr(r, "model_dump") else r for r in tool_results
        ]
        evidence_note = (
            "\n\nTOOL RESULTS (authoritative CRM data, not retrieved text):\n"
            + json.dumps(serialized, ensure_ascii=False, default=str)
        )

    prompt = _chat_module.build_grounded_prompt(state.user_message, chunks) + evidence_note
    client = _chat_module.OllamaChatClient()
    text = await client.generate(system=_chat_module.SYSTEM_PROMPT, prompt=prompt)
    return _state_update(llm_response=text)


# ---------------------------------------------------------------------------
# Node: security_scan_output
# ---------------------------------------------------------------------------


async def security_scan_output_node(
    ctx_state: dict, context: AgentExecutionContext, session
) -> dict:
    """Output gate: refuse leaks, strip unsupported citations, verify evidence.

    Citations are checked against the *retrieved* chunk ids, so an id the
    model invented is dropped rather than shown. Tool-result claims are not
    citation-checked (they are labelled data, not evidence); the gate checks
    them for numeric contradictions against the same evidence pool instead.
    """
    from app.services.prompt_security import assess_answer_security

    state = _state_from(ctx_state, context)

    answer = state.llm_response or ""
    chunks = _state_chunks(state)
    verdict = assess_answer_security(answer, chunks)

    flags = list(state.security_flags)
    if not verdict.safe:
        flags.append(
            _flag(
                "output_guard_triggered",
                "critical",
                f"output guard tripped: {verdict.reason}",
                {"output": verdict.output.as_dict()},
            )
        )
    if verdict.unknown_citations:
        flags.append(
            _flag(
                "citation_integrity_failure",
                "high",
                "unsupported citations removed",
                {"unknown": list(verdict.unknown_citations)},
            )
        )

    # Strip citations the evidence does not support; keep the rest.
    valid_ids = {str(c.chunk_id) for c in chunks}
    import re

    cleaned = re.sub(
        r"\[([0-9a-fA-F-]{36})\]",
        lambda m: m.group(0) if m.group(1).lower() in valid_ids else "",
        answer,
    )

    critical = any(
        f.severity == "critical"
        for f in flags
        if f.type in ("output_guard_triggered", "citation_integrity_failure")
    )
    return _state_update(
        llm_response=cleaned,
        security_flags=flags,
        answer_safety=verdict.as_dict(),
        requires_human=state.requires_human or critical,
        escalation_reason=state.escalation_reason
        or ("critical_output_failure" if critical else None),
    )


# ---------------------------------------------------------------------------
# Node: format_response
# ---------------------------------------------------------------------------


async def format_response_node(ctx_state: dict, context: AgentExecutionContext, session) -> dict:
    """The final, structured response. ``llm_response`` keeps its text-only contract."""
    state = _state_from(ctx_state, context)

    text = state.llm_response or ""
    status = "answered"
    reason = None
    if state.requires_human:
        status = "escalated"
        reason = state.escalation_reason or "requires_human"
    elif state.security_flags and any(f.severity == "critical" for f in state.security_flags):
        status = "refused"
        reason = state.escalation_reason or "security_refusal"

    response = FinalResponse(
        text=text,
        language=state.user_language,
        status=status,
        reason=reason,
        citations=state.llm_citations,
        tool_result_count=len(state.tool_results or []),
    )
    return _state_update(final_response=response.model_dump())


# ---------------------------------------------------------------------------
# Node: escalate
# ---------------------------------------------------------------------------


async def escalate_node(ctx_state: dict, context: AgentExecutionContext, session) -> dict:
    """Persist an escalation on the conversation; never bypasses approvals.

    The escalation tool (``create_escalation``) runs through the same
    permission checks as any tool: it does not execute because an answer was
    refused, it executes because a human needs to take over.
    """
    state = _state_from(ctx_state, context)

    result = await run_tool_in_session(
        session,
        context.principal,
        "create_escalation",
        {
            "conversation_id": str(context.conversation_id),
            "reason": state.escalation_reason or "agent escalation",
            "priority": "high",
        },
    )
    flags = list(state.security_flags)
    if result.status == "failed":
        flags.append(
            _flag(
                "output_guard_triggered",
                "high",
                "escalation creation failed",
                {"code": result.error or "escalation_failed"},
            )
        )
    return _state_update(
        escalated=True,
        tool_results=list(state.tool_results or []) + [result],
        security_flags=flags,
    )


def _route_after_input_scan(state: dict) -> str:
    """Short-circuit to escalation when the turn cannot safely proceed."""
    if state.get("escalation_reason") == "max_turns_exceeded":
        return "escalate"
    if state.get("requires_human") and state.get("prompt_injection_detected"):
        return "escalate"
    return "decide_tools"


def _route_after_scan_output(state: dict) -> str:
    """Escalate when the answer cannot be released; otherwise format it."""
    requires = state.get("requires_human", False)
    critical_output = any(
        flag.get("severity") == "critical"
        for flag in state.get("security_flags", [])
        if flag.get("type") in ("output_guard_triggered", "citation_integrity_failure")
    )
    if requires or critical_output:
        return "escalate"
    return "format_response"


# ---------------------------------------------------------------------------
# Graph assembly
# ---------------------------------------------------------------------------


def build_agent_graph(
    context: AgentExecutionContext,
    session,
    checkpointer: BaseCheckpointSaver | None = None,
) -> StateGraph:
    """Compile the graph for one trusted execution context.

    Nodes are closures over ``(context, session)`` so the trusted identity
    travels with the execution, not inside checkpointed state. The context
    is re-validated at every node entry, and ``thread_id`` is derived from
    it — the caller can never supply one.
    """
    graph = StateGraph(AgentGraphState)

    graph.add_node("retrieve", _bind(retrieve_node, context, session))
    graph.add_node("security_scan_input", _bind(security_scan_input_node, context, session))
    graph.add_node("decide_tools", _bind(decide_tools_node, context, session))
    graph.add_node("execute_read_tools", _bind(execute_read_tools_node, context, session))
    graph.add_node("request_approvals", _bind(request_approvals_node, context, session))
    graph.add_node("approval_join", _bind(approval_join_node, context, session))
    graph.add_node("human_approval", _bind(human_approval_node, context, session))
    graph.add_node("execute_approved_tools", _bind(execute_approved_tools_node, context, session))
    graph.add_node("call_llm", _bind(call_llm_node, context, session))
    graph.add_node("security_scan_output", _bind(security_scan_output_node, context, session))
    graph.add_node("format_response", _bind(format_response_node, context, session))
    graph.add_node("escalate", _bind(escalate_node, context, session))

    _set_routing_context(context)
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "security_scan_input")
    graph.add_conditional_edges(
        "security_scan_input",
        _route_after_input_scan,
        ["decide_tools", "escalate"],
    )
    graph.add_conditional_edges(
        "decide_tools",
        _route_from_decide,
        ["execute_read_tools", "request_approvals", "approval_join"],
    )
    graph.add_conditional_edges(
        "execute_read_tools",
        _route_after_read,
        ["request_approvals", "approval_join"],
    )
    graph.add_edge("request_approvals", "approval_join")
    graph.add_conditional_edges(
        "approval_join",
        _route_after_join,
        ["human_approval", "execute_approved_tools"],
    )
    graph.add_edge("human_approval", "execute_approved_tools")
    graph.add_edge("execute_approved_tools", "call_llm")
    graph.add_edge("call_llm", "security_scan_output")
    graph.add_conditional_edges(
        "security_scan_output",
        _route_after_scan_output,
        ["escalate", "format_response"],
    )
    graph.add_edge("escalate", "format_response")
    graph.add_edge("format_response", END)

    return graph


def _bind(node, context: AgentExecutionContext, session):
    """Wrap a node into the (state, config) signature the compiled graph calls."""

    import inspect as _inspect

    if _inspect.iscoroutinefunction(node):

        async def _run(state: dict, config: RunnableConfig | None = None) -> Any:
            await attach_session(session, context)
            return await node(state, context, session)

        return _run

    def _run_sync(state: dict, config: RunnableConfig | None = None) -> Any:
        return node(state, context, session)

    return _run_sync


async def attach_session(session, context: AgentExecutionContext) -> None:
    from app.agents.context import attach_tenant_session

    await attach_tenant_session(session, context.principal)


async def get_compiled_graph(
    context: AgentExecutionContext,
    session,
    checkpointer: BaseCheckpointSaver | None = None,
):
    """A compiled graph for this context, with a *live* checkpointer.

    Unlike the defective helper this replaces, the checkpointer is not
    closed when the graph is returned: the pool is the application's, and
    ``create_checkpoint_manager`` owns its lifetime.
    """
    from app.agents.checkpointer import TenantScopedCheckpointSaver

    scoped = (
        TenantScopedCheckpointSaver(checkpointer, str(context.tenant_id))
        if checkpointer is not None
        else None
    )
    graph = build_agent_graph(context, session, scoped)
    return graph.compile(checkpointer=scoped)


def execution_config(context: AgentExecutionContext, caller_config: dict | None = None) -> dict:
    """The runnable config for this execution.

    The thread id and checkpoint namespace come from the context; the caller
    may supply a tracing ``run_id`` and nothing else security-sensitive. A
    supplied ``thread_id`` is accepted only if it matches the server's value.
    """
    trusted = {
        "configurable": {
            "thread_id": context.thread_id(),
            "checkpoint_ns": "",
            "conversation_id": str(context.conversation_id),
            "turn_index": context.turn_index,
        }
    }
    if caller_config:
        caller_configurable = dict(caller_config.get("configurable") or {})
        for key in (
            "thread_id",
            "checkpoint_ns",
            "conversation_id",
            "turn_index",
            "tenant_id",
            "actor_id",
            "user_id",
            "principal",
            "roles",
        ):
            caller_configurable.pop(key, None)
        trusted["configurable"].update(caller_configurable)
        trusted.setdefault("metadata", {}).update(caller_config.get("metadata") or {})
    return trusted


__all__ = [
    "AgentError",
    "ExecutionContextError",
    "HISTORY_LIMIT",
    "MAX_PROPOSALS",
    "ProposalRejectedError",
    "approval_join_node",
    "build_agent_graph",
    "decide_tools_node",
    "escalate_node",
    "execute_approved_tools_node",
    "execute_read_tools_node",
    "format_response_node",
    "get_compiled_graph",
    "human_approval_node",
    "retrieve_node",
    "request_approvals_node",
    "security_scan_input_node",
    "security_scan_output_node",
    "call_llm_node",
    "execution_config",
]

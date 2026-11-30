"""Top-level multi-agent LangGraph orchestration (P4.3.7).

Native extension of Phase 4.2: reuses its checkpointer, tenant context, audit,
tool registry, approvals and security scanners. Specialists run sequentially on
a single session (no shared session across concurrent branches) and produce
typed, checkpoint-safe results consumed by the Supervisor.
"""

from __future__ import annotations

import uuid
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.checkpointer import TenantScopedCheckpointSaver
from app.agents.context import AgentExecutionContext
from app.agents.contracts import AgentResult
from app.agents.supervisor import build_plan
from app.services.audit import record_event
from app.services.prompt_security import validate_answer_output


class MultiAgentState(TypedDict, total=False):
    conversation_id: str
    tenant_id: str
    actor_id: str
    user_message: str
    user_language: str
    intent_proposal: str | None
    supervisor_plan: dict[str, Any] | None
    agent_tasks: list[dict[str, Any]]
    agent_results: list[dict[str, Any]]
    task_graph_valid: bool
    coordination_events: list[str]
    arbitration: dict[str, Any] | None
    delegation_count: int
    handoff: dict[str, Any] | None
    final_response: dict[str, Any] | None
    security_flags: list[dict[str, Any]]
    requires_human: bool
    escalated: bool


def _initial_state(context: AgentExecutionContext, message: str, language: str) -> MultiAgentState:
    return {
        "conversation_id": str(context.conversation_id),
        "tenant_id": str(context.tenant_id),
        "actor_id": str(context.user_id),
        "user_message": message[:4000],
        "user_language": language,
        "agent_tasks": [],
        "agent_results": [],
        "task_graph_valid": True,
        "coordination_events": [],
        "arbitration": None,
        "delegation_count": 0,
        "security_flags": [],
        "requires_human": False,
        "escalated": False,
    }


async def _emit(
    session, context, action: str, description: str, details: dict | None = None
) -> None:
    from app.models.audit_event import AuditEventSeverity, AuditEventType

    await record_event(
        session,
        tenant_id=context.tenant_id,
        actor_id=context.user_id,
        action=action,
        resource_type="agent_execution",
        resource_id=str(context.conversation_id),
        description=description[:200],
        details=details or {},
        category=AuditEventType.USER_ACTION,
        severity=AuditEventSeverity.WARNING if "escalat" in action else AuditEventSeverity.INFO,
        actor_type="ai",
    )
    await session.commit()


def supervisor_node(context: AgentExecutionContext, session: AsyncSession):
    async def node(state: MultiAgentState) -> dict:
        from app.agents.planning import build_dependency_plan, validate_task_graph
        from app.observability.metrics import AGENT_PLANS

        permissions = frozenset(p.value for p in context.permissions)
        seen = frozenset(
            (r["assigned_agent"], r["intent"], r["input_digest"])
            for r in state.get("agent_results", [])
        )
        plan = build_plan(
            message=state["user_message"],
            conversation_id=context.conversation_id,
            tenant_id=context.tenant_id,
            requester_id=context.user_id,
            parent_execution_id=uuid.UUID(state["conversation_id"]),
            principal_permissions=permissions,
            proposed_intent=state.get(
                "intent_proposal"
            ),  # untrusted proposal; validated by build_plan
            existing_delegations=state.get("delegation_count", 0),
            seen_signatures=seen,
        )
        plan = build_dependency_plan(
            intent=plan.intent, language=plan.language, tasks=list(plan.tasks)
        )
        valid, reason, waves = validate_task_graph(
            list(plan.tasks), tenant_id=context.tenant_id, requester_id=context.user_id
        )
        if not valid:
            from app.observability.metrics import AGENT_COORDINATION

            AGENT_PLANS.labels(outcome="rejected").inc()
            if reason == "loop_detected":
                AGENT_COORDINATION.labels(event="loop_detected").inc()
            await _emit(
                session,
                context,
                "agent.plan_rejected",
                reason or "invalid",
                {"reason": reason or "invalid"},
            )
            return {
                "supervisor_plan": plan.model_dump(mode="json"),
                "agent_tasks": [],
                "task_graph_valid": False,
                "requires_human": True,
                "escalated": True,
                "handoff": {
                    "reason": reason or "invalid_plan",
                    "conversation_id": state["conversation_id"],
                    "tenant_id": state["tenant_id"],
                },
                "delegation_count": state.get("delegation_count", 0),
            }
        AGENT_PLANS.labels(outcome="accepted").inc()
        tasks = [t.model_dump(mode="json") for t in plan.tasks]
        for task in tasks:
            task["input_digest"] = task["task_id"]  # deterministic id acts as signature proxy
        await _emit(
            session,
            context,
            "agent.supervisor_route",
            f"intent={plan.intent}",
            {
                "intent": plan.intent,
                "tasks": [t["assigned_agent"] for t in tasks],
                "waves": len(waves),
            },
        )
        return {
            "supervisor_plan": plan.model_dump(mode="json"),
            "agent_tasks": tasks,
            "task_graph_valid": True,
            "delegation_count": state.get("delegation_count", 0) + len(tasks),
        }

    return node


def run_specialists_node(context: AgentExecutionContext, session: AsyncSession):
    async def node(state: MultiAgentState) -> dict:
        from app.agents.contracts import AgentTask
        from app.agents.scheduler import execute_plan

        if state.get("task_graph_valid") is False:
            return {"agent_results": list(state.get("agent_results", []))}
        tasks = [AgentTask.model_validate(t) for t in state.get("agent_tasks", [])]
        prior = [AgentResult.model_validate(r) for r in state.get("agent_results", [])]
        results, _reason, events = await execute_plan(context, session, tasks, prior)
        await _emit(
            session,
            context,
            "agent.specialists_completed",
            f"results={len(results)}",
            {"events": events[:20]},
        )
        return {
            "agent_results": [r.model_dump(mode="json") for r in results],
            "coordination_events": events,
        }

    return node


def aggregate_node(context: AgentExecutionContext, session: AsyncSession):
    async def node(state: MultiAgentState) -> dict:
        from app.agents.arbitration import arbitrate

        results = [AgentResult.model_validate(r) for r in state.get("agent_results", [])]
        language = state.get("user_language", "ar")
        valid_citations = {c for r in results for c in r.citation_refs}
        arb = arbitrate(results, valid_citation_ids=valid_citations)
        escalation = [r for r in results if r.requires_escalation]
        missing_required = [
            t["task_id"]
            for t in state.get("agent_tasks", [])
            if t.get("failure_policy") == "required"
            and not any(str(r.task_id) == t["task_id"] and r.status == "completed" for r in results)
        ]
        conflicts = arb.unresolved_conflicts
        text = "\n".join(dict.fromkeys(arb.summaries)).strip()[:4000]
        qualified = bool(conflicts) or bool(missing_required)
        requires_human = bool(escalation) or len(results) == 0 or qualified
        handoff = None
        if requires_human:
            reason = (
                escalation[0].escalation_reason
                if escalation
                else "conflicting_or_missing_results"
                if qualified
                else "no_specialist_result"
            )
            handoff = {
                "reason": reason,
                "conversation_id": state["conversation_id"],
                "tenant_id": state["tenant_id"],
                "evidence_refs": [str(e.chunk_id) for e in arb.evidence_refs[:8]],
            }
        if requires_human:
            from app.observability.metrics import AGENT_COORDINATION

            AGENT_COORDINATION.labels(event="escalation").inc()
        await _emit(
            session,
            context,
            "agent.aggregate",
            f"results={len(results)} human={requires_human}",
            {
                "result_count": len(results),
                "citation_count": len(arb.citation_refs),
                "conflicts": len(conflicts),
                "missing": len(missing_required),
            },
        )
        return {
            "final_response": {
                "text": text,
                "language": language,
                "status": "escalated" if requires_human else ("answered" if text else "refused"),
                "citations": [str(c) for c in arb.citation_refs[:16]],
                "tool_result_count": len(arb.tool_refs),
                "qualified": qualified,
            },
            "requires_human": requires_human,
            "escalated": requires_human,
            "handoff": handoff,
            "arbitration": arb.model_dump(mode="json"),
        }

    return node


def finalize_node(context: AgentExecutionContext, session: AsyncSession):
    async def node(state: MultiAgentState) -> dict:
        response = dict(state.get("final_response") or {})
        text = response.get("text", "")
        guard = validate_answer_output(text)
        flags = list(state.get("security_flags", []))
        if guard.violations:
            flags.append(
                {
                    "type": "output_guard_triggered",
                    "severity": "high",
                    "description": "answer blocked by output guard",
                }
            )
            response.update({"text": "", "status": "refused"})
        return {"final_response": response, "security_flags": flags}

    return node


def build_multi_agent_graph(context: AgentExecutionContext, session: AsyncSession) -> StateGraph:
    graph = StateGraph(MultiAgentState)
    graph.add_node("supervisor", supervisor_node(context, session))
    graph.add_node("run_specialists", run_specialists_node(context, session))
    graph.add_node("aggregate", aggregate_node(context, session))
    graph.add_node("finalize", finalize_node(context, session))
    graph.add_edge(START, "supervisor")
    graph.add_edge("supervisor", "run_specialists")
    graph.add_edge("run_specialists", "aggregate")
    graph.add_edge("aggregate", "finalize")
    graph.add_edge("finalize", END)
    return graph


async def get_compiled_multi_agent_graph(
    context: AgentExecutionContext,
    session: AsyncSession,
    checkpointer=None,
):

    scoped = (
        TenantScopedCheckpointSaver(checkpointer, str(context.tenant_id))
        if checkpointer is not None
        else None
    )
    return build_multi_agent_graph(context, session).compile(checkpointer=scoped)


async def run_multi_agent(
    context: AgentExecutionContext,
    session: AsyncSession,
    message: str,
    checkpointer=None,
    *,
    proposed_intent: str | None = None,
) -> dict:
    """Run one multi-agent turn with a trusted context."""
    from app.agents.graph import execution_config

    state = _initial_state(context, message, "en" if _is_english(message) else "ar")
    if proposed_intent:
        state["intent_proposal"] = proposed_intent[:64]
    compiled = await get_compiled_multi_agent_graph(context, session, checkpointer)
    return await compiled.ainvoke(state, config=execution_config(context))


def _is_english(text: str) -> bool:
    import re

    arabic = len(re.findall(r"[\u0600-\u06FF]", text or ""))
    latin = len(re.findall(r"[A-Za-z]", text or ""))
    return latin > arabic


__all__ = [
    "MultiAgentState",
    "build_multi_agent_graph",
    "get_compiled_multi_agent_graph",
    "run_multi_agent",
]


async def delegate_write_to_governed_graph(
    context: AgentExecutionContext,
    session: AsyncSession,
    checkpointer,
    *,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict:
    """Delegate a specialist-proposed WRITE to the Phase 4.2 governed graph.

    Approval, HITL interrupt, durable dispatch, fingerprint validation and
    idempotent execution stay entirely in the existing graph. This function
    only forwards an untrusted proposal for governance; it does not grant any
    capability or bypass any check.
    """
    from app.agents.graph import build_agent_graph, execution_config

    state = {
        "conversation_id": str(context.conversation_id),
        "tenant_id": str(context.tenant_id),
        "actor_id": str(context.user_id),
        "user_message": f"delegated write: {tool_name}",
        "user_language": "ar",
        "turn_count": 0,
        "max_turns": 10,
        "llm_tool_proposal": [{"name": tool_name, "arguments": arguments}],
    }
    graph = build_agent_graph(context, session).compile(checkpointer=checkpointer)
    return await graph.ainvoke(state, config=execution_config(context))

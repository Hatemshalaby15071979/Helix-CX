"""Specialist agent implementations (P4.3.3–P4.3.6).

Each specialist is a bounded function executing inside the trusted
`AgentExecutionContext` and reusing existing Phase 4.2 services. Specialists
never alter identity, permissions, or approval state; agent-to-agent inputs are
treated as untrusted data.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.context import AgentExecutionContext
from app.agents.contracts import (
    AgentError,
    AgentErrorCode,
    AgentResult,
    AgentRole,
    AgentTask,
    EvidenceRef,
)
from app.agents.supervisor import failed_result
from app.services.answerability import assess_answerability
from app.services.prompt_security import assess_evidence_security, trusted_retrieval_result
from app.services.tool_registry import ToolContext, ToolError, dispatch_tool


async def _knowledge(
    task: AgentTask, context: AgentExecutionContext, session: AsyncSession
) -> AgentResult:
    """Knowledge Agent: grounded retrieval with quarantine + answerability."""
    from app.services.embeddings import OllamaEmbeddingClient
    from app.services.retrieval import retrieve

    message = str(task.validated_input.get("message", ""))[:4000]
    try:
        result = await retrieve(
            session,
            tenant_id=context.tenant_id,
            query=message,
            embedder=OllamaEmbeddingClient(),
            top_k=8,
        )
    except Exception:
        return failed_result(task, AgentErrorCode.PROVIDER_ERROR, "retrieval unavailable")

    security = assess_evidence_security(message, result.chunks)
    trusted = trusted_retrieval_result(result, security.trusted_chunks)
    decision = assess_answerability(trusted)

    evidence = [
        EvidenceRef(
            chunk_id=c.chunk_id,
            document_id=c.document_id,
            document_title=c.document_title,
            excerpt=c.text[:500],
            score=c.score,
            language=c.document_language,
        )
        for c in trusted.chunks[:8]
    ]
    if security.input_blocked or decision.outcome.value in {"insufficient", "invalid_source"}:
        return AgentResult(
            agent=AgentRole.KNOWLEDGE,
            task_id=task.task_id,
            status="completed",
            summary="",
            evidence_refs=evidence,
            requires_escalation=True,
            escalation_reason="answerability_failure",
            error=AgentError(code=AgentErrorCode.NO_EVIDENCE, detail="no usable evidence"),
        )
    return AgentResult(
        agent=AgentRole.KNOWLEDGE,
        task_id=task.task_id,
        status="completed",
        summary="",
        evidence_refs=evidence,
        citation_refs=[c.chunk_id for c in trusted.chunks[:8]],
        confidence=0.7 if decision.outcome.value == "sufficient" else 0.4,
    )


async def _crm(
    task: AgentTask, context: AgentExecutionContext, session: AsyncSession
) -> AgentResult:
    """CRM Agent: read-only lookups via the governed tool registry."""
    customer_id = task.validated_input.get("customer_id")
    if not customer_id:
        return AgentResult(
            agent=AgentRole.CRM,
            task_id=task.task_id,
            status="completed",
            summary="",
            requires_escalation=True,
            escalation_reason="customer_reference_required",
        )
    try:
        customer_id = uuid.UUID(str(customer_id))
    except (ValueError, TypeError):
        return failed_result(task, AgentErrorCode.INVALID_TASK, "invalid customer reference")

    outputs: list[str] = []
    tool_refs: list[uuid.UUID] = []
    for name in ("get_customer", "get_customer_cases"):
        if name not in task.approved_capabilities and name == "get_customer_cases":
            continue  # caller lacks permission for extra lookups
        try:
            execution = await dispatch_tool(
                ToolContext(session=session, principal=context.principal),
                name,
                {"customer_id": str(customer_id)}
                if name == "get_customer_cases"
                else {"customer_id": str(customer_id)},
            )
        except ToolError as exc:
            return failed_result(task, AgentErrorCode.TOOL_DENIED, exc.code)
        except Exception:
            return failed_result(task, AgentErrorCode.PROVIDER_ERROR, "crm unavailable")
        tool_refs.append(execution.interaction_id)
        outputs.append(
            str(execution.output.model_dump(mode="json"))[:1000] if execution.output else ""
        )

    return AgentResult(
        agent=AgentRole.CRM,
        task_id=task.task_id,
        status="completed",
        summary="\n".join(outputs),
        tool_refs=tool_refs,
        confidence=0.8,
    )


async def _support(
    task: AgentTask,
    context: AgentExecutionContext,
    session: AsyncSession,
    *,
    prior_results: list[AgentResult] | None = None,
) -> AgentResult:
    """Customer Support Agent: generate a grounded, bilingual answer."""
    message = str(task.validated_input.get("message", ""))[:4000]
    language = str(task.validated_input.get("language", "ar"))
    evidence_text = "\n".join(
        f"{e.document_title}: {e.excerpt}"
        for r in (prior_results or [])
        for e in r.evidence_refs[:4]
    )
    crm_text = "\n".join(r.summary for r in (prior_results or []) if r.agent == AgentRole.CRM)[
        :2000
    ]
    if not evidence_text and not crm_text:
        return AgentResult(
            agent=AgentRole.CUSTOMER_SUPPORT,
            task_id=task.task_id,
            status="completed",
            summary="",
            requires_escalation=True,
            escalation_reason="insufficient_evidence",
            error=AgentError(code=AgentErrorCode.NO_EVIDENCE, detail="no evidence for answer"),
        )
    try:
        from app.services.chat import OllamaChatClient

        system = (
            "You answer only from supplied evidence and CRM data. "
            "Never invent facts; if absent, say so. Reply in the customer's language."
        )
        prompt = f"Customer ({language}): {message}\nEvidence:\n{evidence_text}\nCRM:\n{crm_text}"
        summary = (await OllamaChatClient().generate(system=system, prompt=prompt))[:4000]
    except Exception:
        return failed_result(task, AgentErrorCode.PROVIDER_ERROR, "generation unavailable")
    return AgentResult(
        agent=AgentRole.CUSTOMER_SUPPORT,
        task_id=task.task_id,
        status="completed",
        summary=summary,
        citation_refs=[c for r in (prior_results or []) for c in r.citation_refs[:8]],
        confidence=0.6,
    )


async def _escalation(
    task: AgentTask,
    context: AgentExecutionContext,
    session: AsyncSession,
    *,
    prior_results: list[AgentResult] | None = None,
    reason: str = "unresolved",
) -> AgentResult:
    """Escalation Agent: structured handoff, no new WRITE capabilities."""
    from app.models.audit_event import AuditEventSeverity, AuditEventType
    from app.services.audit import record_event

    await record_event(
        session,
        tenant_id=context.tenant_id,
        actor_id=context.user_id,
        action="agent.escalation",
        resource_type="conversation",
        resource_id=str(context.conversation_id),
        description=reason[:200],
        category=AuditEventType.SECURITY,
        severity=AuditEventSeverity.WARNING,
    )
    await session.commit()
    refs = [e for r in (prior_results or []) for e in r.evidence_refs[:4]]
    tool_refs = [t for r in (prior_results or []) for t in r.tool_refs[:8]]
    return AgentResult(
        agent=AgentRole.ESCALATION,
        task_id=task.task_id,
        status="completed",
        summary=f"Human handoff required: {reason[:200]}",
        evidence_refs=refs,
        tool_refs=tool_refs,
        requires_escalation=True,
        escalation_reason=reason[:200],
    )


SPECIALISTS = {
    AgentRole.KNOWLEDGE: _knowledge,
    AgentRole.CRM: _crm,
    AgentRole.CUSTOMER_SUPPORT: _support,
    AgentRole.ESCALATION: _escalation,
}


async def run_specialist(
    task: AgentTask,
    context: AgentExecutionContext,
    session: AsyncSession,
    *,
    prior_results: list[AgentResult] | None = None,
) -> AgentResult:
    """Dispatch one bounded specialist task; never raises on untrusted input."""
    handler = SPECIALISTS.get(task.assigned_agent)
    if handler is None:
        return failed_result(task, AgentErrorCode.INVALID_TASK, "unknown specialist")
    try:
        if task.assigned_agent in {AgentRole.CUSTOMER_SUPPORT, AgentRole.ESCALATION}:
            return await handler(task, context, session, prior_results=prior_results or [])
        return await handler(task, context, session)
    except Exception:
        return failed_result(task, AgentErrorCode.PROVIDER_ERROR, "specialist failed")


__all__ = ["run_specialist", "SPECIALISTS"]

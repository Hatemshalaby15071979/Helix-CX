"""Authenticated agent invocation, status, approval, and resume API.

All identity is derived from the authenticated Principal. Callers cannot supply
tenant_id, actor_id, thread_id, checkpoint_ns, or execution config overrides.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.checkpointer import get_checkpoint_manager
from app.agents.context import (
    AgentContextError,
    AgentExecutionContext,
    thread_id_for,
    validate_state_against_context,
)
from app.agents.graph import execution_config, get_compiled_graph
from app.core.deps import Principal, require
from app.core.permissions import Permission
from app.db import get_session
from app.models import Approval, Conversation
from app.models.audit_event import AuditEventSeverity, AuditEventType
from app.services.approvals import ApprovalError
from app.services.audit import record_event
from app.services.temporal import as_utc

agents_router = APIRouter(prefix="/agents")


class AgentRunRequest(BaseModel):
    conversation_id: uuid.UUID
    message: str = Field(min_length=1, max_length=4000)
    turn_index: int = Field(default=0, ge=0)


class AgentResumeRequest(BaseModel):
    approval_id: uuid.UUID
    decision: str = Field(pattern="^(approved|rejected)$")
    notes: str | None = Field(default=None, max_length=1000)


class AgentRunResponse(BaseModel):
    thread_id: str
    conversation_id: uuid.UUID
    turn_index: int
    status: str
    interrupt: dict[str, Any] | None = None
    result: dict[str, Any] | None = None


async def _get_conversation(
    session: AsyncSession, conversation_id: uuid.UUID, tenant_id: uuid.UUID
) -> Conversation:
    row = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.tenant_id == tenant_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return row


def _response(
    thread_id: str, conversation_id: uuid.UUID, turn_index: int, out: dict[str, Any]
) -> AgentRunResponse:
    interrupts = out.get("__interrupt__")
    interrupt_payload = None
    if interrupts:
        first = interrupts[0]
        interrupt_payload = getattr(first, "value", first)
        if not isinstance(interrupt_payload, dict):
            interrupt_payload = {"value": str(interrupt_payload)}
    # Never expose private graph state/reasoning; return safe summary only.
    safe_result = None
    for k in ("final_response", "response_language", "citations", "escalation"):
        if k in out:
            safe_result = safe_result or {}
            safe_result[k] = out.get(k)
    return AgentRunResponse(
        thread_id=thread_id,
        conversation_id=conversation_id,
        turn_index=turn_index,
        status="interrupted" if interrupt_payload else "completed",
        interrupt=interrupt_payload,
        result=safe_result,
    )


@agents_router.post("/runs", response_model=AgentRunResponse)
async def start_agent_run(
    payload: AgentRunRequest,
    principal: Principal = Depends(require(Permission.TOOL_EXECUTE)),
    session: AsyncSession = Depends(get_session),
) -> AgentRunResponse:
    conversation = await _get_conversation(session, payload.conversation_id, principal.tenant_id)
    manager = get_checkpoint_manager()
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent checkpointing unavailable",
        )

    thread_id = thread_id_for(principal.tenant_id, conversation.id, payload.turn_index)
    try:
        ctx = AgentExecutionContext(
            principal=principal,
            conversation_id=conversation.id,
            execution_thread=thread_id,
            turn_index=payload.turn_index,
            initial_input={"message": payload.message},
        )
        state = {
            "tenant_id": str(principal.tenant_id),
            "conversation_id": str(conversation.id),
            "conversation_turn_index": payload.turn_index,
            "actor_id": str(principal.user_id),
            "actor_roles": list(principal.roles),
            "user_message": payload.message,
        }
        validate_state_against_context(state, ctx)
    except AgentContextError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    compiled = await get_compiled_graph(ctx, session, manager.checkpointer)
    out = await compiled.ainvoke(state, config=execution_config(ctx))
    return _response(thread_id, conversation.id, payload.turn_index, out)


@agents_router.get("/runs/{conversation_id}/{turn_index}", response_model=AgentRunResponse)
async def get_agent_run(
    conversation_id: uuid.UUID,
    turn_index: int,
    principal: Principal = Depends(require(Permission.TOOL_EXECUTE)),
    session: AsyncSession = Depends(get_session),
) -> AgentRunResponse:
    conversation = await _get_conversation(session, conversation_id, principal.tenant_id)
    manager = get_checkpoint_manager()
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent checkpointing unavailable",
        )
    thread_id = thread_id_for(principal.tenant_id, conversation.id, turn_index)
    ctx = AgentExecutionContext(
        principal=principal,
        conversation_id=conversation.id,
        execution_thread=thread_id,
        turn_index=turn_index,
    )
    compiled = await get_compiled_graph(ctx, session, manager.checkpointer)
    snap = await compiled.aget_state(execution_config(ctx))
    values = dict(snap.values or {}) if snap else {}
    status_str = "interrupted" if (snap and snap.next) else ("completed" if values else "not_found")
    if status_str == "not_found":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return _response(thread_id, conversation.id, turn_index, values)


@agents_router.post("/runs/{conversation_id}/{turn_index}/resume", response_model=AgentRunResponse)
async def resume_agent_run(
    conversation_id: uuid.UUID,
    turn_index: int,
    payload: AgentResumeRequest,
    principal: Principal = Depends(require(Permission.APPROVAL_DECIDE)),
    session: AsyncSession = Depends(get_session),
) -> AgentRunResponse:
    conversation = await _get_conversation(session, conversation_id, principal.tenant_id)
    manager = get_checkpoint_manager()
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent checkpointing unavailable",
        )

    # 1-6: authenticate/authorize/ownership/expiry/self-approval via trusted services
    approval = await session.get(Approval, payload.approval_id)
    if approval is None or approval.tenant_id != principal.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")
    # Durable ownership: reject an approval bound to a different conversation or
    # execution thread. Legacy NULL-bound approvals remain valid.
    if approval.conversation_id is not None and approval.conversation_id != conversation.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Approval belongs to another conversation"
        )
    expected_thread = thread_id_for(principal.tenant_id, conversation.id, turn_index)
    if approval.execution_thread is not None and approval.execution_thread != expected_thread:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Approval belongs to another execution"
        )

    # Persist decision before resume (7-8)
    approved = payload.decision == "approved"
    dispatch = None
    from datetime import UTC, datetime

    now_dt = datetime.now(UTC)
    if approval.status != "pending":
        if approval.status not in {"approved", "rejected"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=f"Approval is {approval.status}"
            )
    else:
        expires = as_utc(approval.expires_at) if approval.expires_at else None
        if expires is not None and now_dt >= expires:
            approval.status = "expired"
            await session.commit()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval expired")
        if approval.requester_id == principal.user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Self-approval forbidden"
            )
        if not principal.can(Permission.APPROVAL_DECIDE):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")
        approval.status = "approved" if approved else "rejected"
        approval.approver_id = principal.user_id
        approval.approved_at = now_dt
        approval.approver_notes = payload.notes
        await record_event(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            action="approval.approved" if approved else "approval.rejected",
            resource_type="approval",
            resource_id=str(approval.id),
            description=f"Approval {approval.status} before agent resume",
            category=AuditEventType.SECURITY,
            severity=AuditEventSeverity.WARNING,
        )
        # Atomic outbox: the decision and its resume dispatch commit together.
        from app.services.resume_dispatcher import enqueue_dispatch

        if approved:
            dispatch = await enqueue_dispatch(
                session,
                tenant_id=principal.tenant_id,
                approval_id=approval.id,
                conversation_id=conversation.id,
                turn_index=turn_index,
                execution_thread=thread_id_for(principal.tenant_id, conversation.id, turn_index),
            )
        else:
            from app.services.resume_dispatcher import cancel_dispatches_for_approval

            await cancel_dispatches_for_approval(session, approval.id)
        await session.commit()
    # 9-15: resume with trusted config reconstructed from persisted records.
    # The checkpointed graph belongs to the requester, not the approver; identity
    # is derived from the approval row by resume_from_dispatch.
    thread_id = thread_id_for(principal.tenant_id, conversation.id, turn_index)
    from app.services.agent_resume import ResumeIdentity, resume_from_dispatch
    from app.services.resume_dispatcher import (
        atomic_claim_by_id,
        complete_dispatch,
        fail_dispatch,
    )

    # On rejection there is no dispatch (it was cancelled atomically with the
    # decision); resume with a server-built identity so the graph reaches its
    # rejected terminal state without executing the WRITE.
    identity = dispatch or ResumeIdentity(
        tenant_id=principal.tenant_id,
        approval_id=approval.id,
        conversation_id=conversation.id,
        turn_index=turn_index,
        execution_thread=thread_id,
    )

    # If we have an approved dispatch, atomically claim it to prevent the
    # background dispatcher from also processing it (G10 duplicate resume fix).
    claimed_dispatch = None
    if dispatch is not None:
        claimed_dispatch = await atomic_claim_by_id(
            session, dispatch_id=dispatch.id, worker_id="api-inline"
        )
        # If claim failed, another worker already claimed it; do not process.
        if claimed_dispatch is None:
            return _response(thread_id, conversation.id, turn_index, None)

    try:
        out = await resume_from_dispatch(session, identity)
    except ApprovalError as exc:
        if claimed_dispatch is not None:
            await fail_dispatch(
                session, claimed_dispatch.id, worker_id="api-inline", error_code=exc.code
            )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.code) from exc
    except Exception:
        # Leave a claimed dispatch for the background worker to retry;
        # never expose the raw exception to the caller.
        raise
    else:
        if claimed_dispatch is not None:
            await complete_dispatch(session, claimed_dispatch.id, worker_id="api-inline")
    return _response(thread_id, conversation.id, turn_index, out)


class MultiAgentRunRequest(BaseModel):
    conversation_id: uuid.UUID
    message: str = Field(min_length=1, max_length=4000)
    proposed_intent: str | None = Field(default=None, max_length=64)


@agents_router.post("/multi/runs", response_model=AgentRunResponse)
async def start_multi_agent_run(
    payload: MultiAgentRunRequest,
    principal: Principal = Depends(require(Permission.TOOL_EXECUTE)),
    session: AsyncSession = Depends(get_session),
) -> AgentRunResponse:
    """Run the Supervisor + specialist orchestration with trusted identity."""
    from app.agents.multi_agent_graph import run_multi_agent

    conversation = await _get_conversation(session, payload.conversation_id, principal.tenant_id)
    manager = get_checkpoint_manager()
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent checkpointing unavailable",
        )

    thread_id = thread_id_for(principal.tenant_id, conversation.id, 0)
    ctx = AgentExecutionContext(
        principal=principal,
        conversation_id=conversation.id,
        execution_thread=thread_id,
        turn_index=0,
    )
    out = await run_multi_agent(
        ctx,
        session,
        payload.message,
        manager.checkpointer,
        proposed_intent=payload.proposed_intent,
    )
    return _response(thread_id, conversation.id, 0, out)

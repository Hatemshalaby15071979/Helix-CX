"""Enterprise console pages and HTMX fragments (P6).

Every handler resolves the caller via the signed session cookie and reuses
existing backend services. No business logic is duplicated in the UI layer.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.checkpointer import get_checkpoint_manager
from app.agents.context import AgentExecutionContext, thread_id_for
from app.agents.multi_agent_graph import run_multi_agent
from app.core.deps import Principal
from app.core.permissions import Permission
from app.db import get_session
from app.models import Approval, VoiceSession
from app.services.conversations import (
    add_message,
    conversation_messages,
    get_conversation,
    list_conversations,
)
from app.services.resume_dispatcher import cancel_dispatches_for_approval, enqueue_dispatch
from app.web import (
    _error,
    _render,
    current_principal,
    require_csrf,
)

enterprise_router = APIRouter()


async def _principal(request: Request, session: AsyncSession) -> Principal:
    # Pages respond 401 to unauthenticated callers; HTMX fragments additionally
    # receive HX-Redirect through the shared error handler in app.web.
    return await current_principal(request, session)


# ---------------------------------------------------------------------------
# Agent Workspace
# ---------------------------------------------------------------------------


@enterprise_router.get("/workspace", response_class=HTMLResponse)
async def workspace_page(request: Request, session: AsyncSession = Depends(get_session)):
    principal = await _principal(request, session)
    conversations = await list_conversations(session, tenant_id=principal.tenant_id, limit=50)
    return _render(
        request, "workspace.html", {"principal": principal, "conversations": conversations}
    )


@enterprise_router.get("/workspace/conversations", response_class=HTMLResponse)
async def workspace_conversations(request: Request, session: AsyncSession = Depends(get_session)):
    principal = await _principal(request, session)
    conversations = await list_conversations(session, tenant_id=principal.tenant_id, limit=50)
    return _render(
        request, "fragments/workspace-conversations.html", {"conversations": conversations}
    )


@enterprise_router.get("/workspace/conversations/{conversation_id}", response_class=HTMLResponse)
async def workspace_conversation(
    request: Request, conversation_id: uuid.UUID, session: AsyncSession = Depends(get_session)
):
    principal = await _principal(request, session)
    conversation = await get_conversation(
        session, conversation_id=conversation_id, tenant_id=principal.tenant_id
    )
    if conversation is None:
        return _error(request, "Conversation not found", status_code=404)
    messages = await conversation_messages(session, conversation, limit=200)
    approvals = (
        (
            await session.execute(
                select_approvals_for_conversation(conversation_id, principal.tenant_id)
            )
        )
        .scalars()
        .all()
    )
    return _render(
        request,
        "fragments/workspace-detail.html",
        {
            "conversation": conversation,
            "messages": messages,
            "approvals": approvals,
            "principal": principal,
        },
    )


def select_approvals_for_conversation(conversation_id: uuid.UUID, tenant_id: uuid.UUID):
    from sqlalchemy import select

    return (
        select(Approval)
        .where(Approval.tenant_id == tenant_id, Approval.conversation_id == conversation_id)
        .order_by(Approval.requested_at.desc())
        .limit(20)
    )


@enterprise_router.post(
    "/workspace/conversations/{conversation_id}/message", response_class=HTMLResponse
)
async def workspace_send_message(
    request: Request,
    conversation_id: uuid.UUID,
    _: None = Depends(require_csrf),
    session: AsyncSession = Depends(get_session),
):
    principal = await _principal(request, session)
    conversation = await get_conversation(
        session, conversation_id=conversation_id, tenant_id=principal.tenant_id
    )
    if conversation is None:
        return _error(request, "Conversation not found", status_code=404)
    form = await request.form()
    content = form.get("content")
    if not isinstance(content, str) or not content.strip():
        return _error(request, "Message is required")
    await add_message(
        session,
        conversation,
        sender_type="user",
        content=content.strip()[:4000],
        sender_id=principal.user_id,
    )

    # Invoke the governed multi-agent flow; no frontend-only answer generation.
    try:
        manager = get_checkpoint_manager()
        turn_index = (
            conversation.context.get("turn_index", 0)
            if isinstance(conversation.context, dict)
            else 0
        )
        ctx = AgentExecutionContext(
            principal=principal,
            conversation_id=conversation.id,
            execution_thread=thread_id_for(principal.tenant_id, conversation.id, turn_index),
            turn_index=turn_index,
        )
        out = await run_multi_agent(ctx, session, content.strip()[:4000], manager.checkpointer)
        answer = out.get("final_response") or {}
        text = str(answer.get("text", ""))[:4000]
        if text:
            await add_message(
                session, conversation, sender_type="bot", content=text, sender_id=None
            )
        activity = out.get("agent_results", [])
    except Exception:
        text = ""
        activity = []
    messages = await conversation_messages(session, conversation, limit=200)
    return _render(
        request,
        "fragments/workspace-detail.html",
        {
            "conversation": conversation,
            "messages": messages,
            "approvals": [],
            "principal": principal,
            "agent_activity": activity,
        },
    )


# ---------------------------------------------------------------------------
# Approval Center
# ---------------------------------------------------------------------------


@enterprise_router.get("/approvals", response_class=HTMLResponse)
async def approvals_page(request: Request, session: AsyncSession = Depends(get_session)):
    principal = await _principal(request, session)
    rows = await approval_list(session, principal)
    return _render(request, "approvals.html", {"principal": principal, "approvals": rows})


async def approval_list(session: AsyncSession, principal: Principal):
    from sqlalchemy import select

    return (
        (
            await session.execute(
                select(Approval)
                .where(Approval.tenant_id == principal.tenant_id)
                .order_by(Approval.requested_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )


@enterprise_router.get("/approvals/list", response_class=HTMLResponse)
async def approvals_list(request: Request, session: AsyncSession = Depends(get_session)):
    principal = await _principal(request, session)
    return _render(
        request,
        "fragments/approvals-list.html",
        {"approvals": await approval_list(session, principal)},
    )


@enterprise_router.post("/approvals/{approval_id}/decision", response_class=HTMLResponse)
async def approval_decision(
    request: Request,
    approval_id: uuid.UUID,
    _: None = Depends(require_csrf),
    session: AsyncSession = Depends(get_session),
):
    principal = await _principal(request, session)
    form = await request.form()
    decision = form.get("decision")
    if decision not in {"approved", "rejected"}:
        return _error(request, "Invalid decision")
    from app.schemas.approval import ApprovalDecision, ApprovalDecisionValue

    payload = ApprovalDecision(decision=ApprovalDecisionValue(decision), notes=None)
    from app.api.approvals import _decide

    try:
        approval = await _decide(
            approval_id=approval_id, decision=payload, principal=principal, session=session
        )
    except HTTPException as exc:
        return _error(request, str(exc.detail))

    if decision == "approved":
        await enqueue_dispatch(
            session,
            tenant_id=principal.tenant_id,
            approval_id=approval.id,
            conversation_id=approval.conversation_id or uuid.uuid4(),
            turn_index=0,
            execution_thread=approval.execution_thread or "unknown",
        )
    else:
        await cancel_dispatches_for_approval(session, approval.id)
    return _render(
        request,
        "fragments/approvals-list.html",
        {"approvals": await approval_list(session, principal)},
    )


# ---------------------------------------------------------------------------
# Supervisor Dashboard (real metrics only)
# ---------------------------------------------------------------------------


@enterprise_router.get("/supervisor", response_class=HTMLResponse)
async def supervisor_page(request: Request, session: AsyncSession = Depends(get_session)):
    principal = await _principal(request, session)
    from app.observability.metrics import REGISTRY

    metrics = {}
    for metric in REGISTRY.collect():
        if metric.name.startswith("agent_") or metric.name.startswith("voice_"):
            for sample in metric.samples:
                if sample.name.endswith("_total") or sample.name.endswith("_count"):
                    labels = ",".join(f"{k}={v}" for k, v in sorted(sample.labels.items()))
                    metrics[f"{sample.name}|{labels}"] = sample.value
    return _render(request, "supervisor.html", {"principal": principal, "metrics": metrics})


# ---------------------------------------------------------------------------
# Admin Console
# ---------------------------------------------------------------------------


@enterprise_router.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request, session: AsyncSession = Depends(get_session)):
    principal = await _principal(request, session)
    if (
        Permission.TENANT_MANAGE not in principal.permissions
        and "admin" not in principal.roles
        and "superadmin" not in principal.roles
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="administrator access required"
        )
    from app.core.config import settings
    from app.voice.providers import build_stt_provider, build_tts_provider

    def safe_status(builder):
        try:
            return "configured" if builder().provider_id != "disabled" else "disabled"
        except Exception:
            return "configuration required"

    voice_status = {
        "stt": safe_status(build_stt_provider),
        "tts": safe_status(build_tts_provider),
        "data_region": settings.VOICE_DATA_REGION or "not configured",
        "retention_policy": settings.VOICE_PROVIDER_RETENTION_POLICY or "not configured",
        "voice_enabled": settings.VOICE_ENABLED,
    }
    return _render(request, "admin.html", {"principal": principal, "voice": voice_status})


# ---------------------------------------------------------------------------
# Voice Workspace
# ---------------------------------------------------------------------------


@enterprise_router.get("/voice", response_class=HTMLResponse)
async def voice_page(request: Request, session: AsyncSession = Depends(get_session)):
    principal = await _principal(request, session)
    from sqlalchemy import select

    from app.core.config import settings

    sessions = (
        (
            await session.execute(
                select(VoiceSession)
                .where(VoiceSession.tenant_id == principal.tenant_id)
                .order_by(VoiceSession.started_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    return _render(
        request,
        "voice.html",
        {
            "principal": principal,
            "voice_enabled": settings.VOICE_ENABLED,
            "sessions": sessions,
        },
    )


@enterprise_router.post("/voice/sessions/create")
async def voice_session_create(
    request: Request,
    conversation_id: uuid.UUID,
    _: None = Depends(require_csrf),
    session: AsyncSession = Depends(get_session),
):
    """Cookie-authenticated voice session creation for the browser console."""
    from app.voice.session import create_session

    principal = await _principal(request, session)
    from app.services.conversations import get_conversation

    conversation = await get_conversation(
        session, conversation_id=conversation_id, tenant_id=principal.tenant_id
    )
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    row = await create_session(
        session, principal, conversation_id=conversation_id, language=conversation.language
    )
    return {"id": str(row.id), "status": row.status, "conversation_id": str(row.conversation_id)}


__all__ = ["enterprise_router"]

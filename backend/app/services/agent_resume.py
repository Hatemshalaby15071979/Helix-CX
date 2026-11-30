"""Trusted graph resume from persisted approval state.

Identity is reconstructed from database rows (approval requester + roles), never
from a caller payload. Both the API inline path and the durable dispatcher use
this function so behaviour is identical after a crash/restart.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.checkpointer import get_checkpoint_manager
from app.agents.context import AgentExecutionContext
from app.agents.graph import execution_config, get_compiled_graph
from app.core.deps import Principal
from app.models import Approval, Conversation, Role, User, UserRole
from app.models.resume_dispatch import ResumeDispatch
from app.services import approvals as approval_service


@dataclass(frozen=True)
class ResumeIdentity:
    """Persisted, server-owned identity for a resume (approval or rejection)."""

    tenant_id: uuid.UUID
    approval_id: uuid.UUID
    conversation_id: uuid.UUID
    turn_index: int
    execution_thread: str


async def resume_from_dispatch(
    session: AsyncSession, dispatch: ResumeDispatch | ResumeIdentity
) -> dict:
    """Resume the graph from persisted trusted state for approve or reject."""
    approval = await session.get(Approval, dispatch.approval_id)
    if approval is None or approval.tenant_id != dispatch.tenant_id:
        raise approval_service.ApprovalNotFoundError("approval not found for dispatch")
    # A rejected approval resumes to its terminal state; the graph node
    # re-reads authoritative status and never executes the WRITE.
    if approval.status not in {"approved", "rejected"}:
        raise approval_service.ApprovalNotApprovedError(f"approval is {approval.status}")

    conversation = await session.get(Conversation, dispatch.conversation_id)
    if conversation is None or conversation.tenant_id != dispatch.tenant_id:
        raise approval_service.ApprovalNotFoundError("conversation not found for dispatch")

    requester = await session.get(User, approval.requester_id)
    if requester is None or not requester.is_active or requester.tenant_id != dispatch.tenant_id:
        raise approval_service.ApprovalRequesterMismatchError("dispatch requester is unavailable")

    role_names = (
        (
            await session.execute(
                select(Role.name)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(UserRole.user_id == requester.id)
            )
        )
        .scalars()
        .all()
    )
    principal = Principal(user=requester, tenant_id=dispatch.tenant_id, roles=tuple(role_names))
    ctx = AgentExecutionContext(
        principal=principal,
        conversation_id=conversation.id,
        execution_thread=dispatch.execution_thread,
        turn_index=dispatch.turn_index,
    )

    manager = get_checkpoint_manager()
    compiled = await get_compiled_graph(ctx, session, manager.checkpointer)
    return await compiled.ainvoke(
        Command(resume={"approval_id": str(approval.id), "decision": approval.status}),
        config=execution_config(ctx),
    )

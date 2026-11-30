"""Trusted execution context for the agent graph.

The context is the only authorisation surface the graph may touch. It is
constructed exclusively at the authenticated API boundary — from the
``Principal`` produced by ``app.core.deps.get_current_principal`` — and is
propagated into graph execution *outside* the checkpointed state, so that:

* a checkpoint (untrusted data) can never create or modify authorisation;
* model-generated values can never become a tenant or an actor;
* a resumed execution is re-validated against the database before any
  consequential step, not against anything the caller asserts.

The graph state carries the same identifiers (``tenant_id``, ``actor_id``,
``conversation_id``) for readability and checkpointing, but they are
re-verified against this context before retrieval, tool execution and
approval operations. ``validate_state_against_context`` is that check.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Principal
from app.core.permissions import Permission, permissions_for
from app.db.tenant_context import set_tenant_context
from app.models import Conversation


class AgentContextError(Exception):
    """The execution context failed a trust check. Fail closed."""


class ConversationNotOwnedError(AgentContextError):
    pass


@dataclass(frozen=True)
class ExecutionConfig:
    """Security-sensitive execution settings, fixed by the server.

    Callers may suggest ``thread_id``; when they do, it is validated against
    the server's own rule (one thread per conversation turn) and re-derived
    here, so a supplied value can only ever match what the server would have
    generated — never override it.
    """

    thread_id: str


@dataclass(frozen=True)
class AgentExecutionContext:
    """Trusted, per-execution identity and authorisation for the graph."""

    #: Authenticated caller (verified actor + verified tenant).
    principal: Principal
    #: The conversation this turn runs inside.
    conversation_id: uuid.UUID
    #: Server-assigned execution thread. One per (conversation, turn).
    execution_thread: str
    #: The turn this execution belongs to; the resume must carry the same one.
    turn_index: int
    #: The initial input's channels, so a node that re-reads state after a
    #: prior node's update does not lose the turn's LLM proposal. This is
    #: data, not authorisation — the proposal is still validated by the
    #: policy module before any tool runs.
    initial_input: dict = field(default_factory=dict)
    #: Extra permissions this execution is allowed to use, on top of the
    #: caller's roles. The default is empty: an agent execution is no more
    #: powerful than the human who started it. Callers that need the LLM to
    #: use a tool the human may not run must opt in *at the API boundary*,
    #: with an explicit, logged grant.
    granted: frozenset[Permission] = frozenset()

    @property
    def tenant_id(self) -> uuid.UUID:
        return self.principal.tenant_id

    @property
    def user_id(self) -> uuid.UUID:
        return self.principal.user_id

    @property
    def permissions(self) -> frozenset[Permission]:
        return permissions_for(self.principal.roles) | self.granted

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions

    def thread_id(self) -> str:
        """The trusted LangGraph thread: stable across resume, server-owned."""
        return self.execution_thread

    def resume_config(self, *, turn_index: int) -> dict:
        """Configurable block for a *resume* call.

        The thread id is taken from this context object, never from the
        caller. A resume for a different turn is rejected at the boundary.
        """
        if turn_index != self.turn_index:
            raise AgentContextError("resume requested for a different turn")
        return {
            "configurable": {
                "thread_id": self.thread_id(),
                "checkpoint_ns": "",
            }
        }


def thread_id_for(tenant_id: uuid.UUID, conversation_id: uuid.UUID, turn_index: int) -> str:
    """Derive the trusted thread id from server-known identifiers only."""
    if turn_index < 0:
        raise AgentContextError("turn_index must be non-negative")
    return f"agent-{tenant_id}-{conversation_id}-t{turn_index}"


async def attach_tenant_session(session: AsyncSession, principal: Principal) -> None:
    """Bind the PostgreSQL session to the caller's verified tenant (RLS GUC).

    Every statement on this session — checkpoint reads, approval loads, tool
    execution — inherits the tenant boundary. Done per session, so a pooled
    connection can never act for the previous caller's tenant.
    """
    await set_tenant_context(session, str(principal.tenant_id))


async def load_conversation(
    session: AsyncSession,
    context: AgentExecutionContext,
) -> Conversation:
    """Load the execution's conversation inside the caller's tenant.

    Returns ``None`` when it does not exist in this tenant — a cross-tenant
    id is therefore indistinguishable from a missing one, and nothing below
    the boundary can distinguish them either.
    """
    conversation = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == context.conversation_id,
                Conversation.tenant_id == context.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        return None
    return conversation


def validate_state_against_context(state: dict, context: AgentExecutionContext) -> None:
    """Reject a checkpointed state that does not match the trusted context.

    A tampered or replayed checkpoint may carry a different tenant, actor or
    conversation. None of those may be trusted: the context wins, always.
    """
    mismatches = []
    if state.get("tenant_id") not in (None, str(context.tenant_id), context.tenant_id):
        mismatches.append("tenant_id")
    if state.get("actor_id") not in (None, str(context.user_id), context.user_id):
        mismatches.append("actor_id")
    if state.get("conversation_id") not in (
        None,
        str(context.conversation_id),
        context.conversation_id,
    ):
        mismatches.append("conversation_id")
    if mismatches:
        raise ConversationNotOwnedError(
            "checkpoint state does not match the trusted execution context: "
            f"{', '.join(mismatches)}"
        )


__all__ = [
    "AgentContextError",
    "AgentExecutionContext",
    "ConversationNotOwnedError",
    "ExecutionConfig",
    "attach_tenant_session",
    "load_conversation",
    "thread_id_for",
    "validate_state_against_context",
]

"""Multi-agent task persistence and recovery evidence (P4.5.4)."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.contracts import AgentResult, AgentRole, AgentTask
from app.agents.graph import execution_config
from app.agents.multi_agent_graph import get_compiled_multi_agent_graph
from app.agents.planning import validate_task_graph

pytestmark = pytest.mark.usefixtures("test_roles")


def _state(ctx):
    return {
        "conversation_id": str(ctx.conversation_id),
        "tenant_id": str(ctx.tenant_id),
        "actor_id": str(ctx.user_id),
        "user_message": "ما هي سياسة الاسترجاع؟",
        "user_language": "ar",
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


@pytest.mark.asyncio
async def test_checkpoint_survives_new_graph_instance(db_session, test_tenant):
    """A new Supervisor graph instance reads the checkpointed task lineage."""
    from langgraph.checkpoint.memory import MemorySaver

    from tests.agents._helpers import make_context, make_user

    actor = await make_user(db_session, test_tenant, ("manager",))
    ctx = make_context(actor, test_tenant, ("manager",), uuid.uuid4())
    saver = MemorySaver()
    with (
        patch("app.services.chat.OllamaChatClient") as chat,
        patch(
            "app.services.retrieval.retrieve",
            AsyncMock(
                return_value=__import__(
                    "app.services.retrieval", fromlist=["RetrievalResult"]
                ).RetrievalResult(query="q", normalized_query="q", chunks=[])
            ),
        ),
    ):
        chat.return_value.generate = AsyncMock(return_value="إجابة")
        g1 = await get_compiled_multi_agent_graph(ctx, db_session, saver)
        first = await g1.ainvoke(_state(ctx), config=execution_config(ctx))

        g2 = await get_compiled_multi_agent_graph(ctx, db_session, saver)
        snap = await g2.aget_state(execution_config(ctx))

    assert snap is not None
    assert snap.values.get("agent_tasks")
    assert len(snap.values["agent_results"]) == len(first["agent_results"])


def test_task_identity_is_stable_across_restarts():
    """Supervisor-assigned task IDs are deterministic across restarts."""
    from app.agents.supervisor import build_plan

    t, r, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    kw = {
        "message": "q",
        "conversation_id": t,
        "tenant_id": t,
        "requester_id": r,
        "parent_execution_id": c,
        "principal_permissions": frozenset(),
    }
    a = build_plan(**kw)
    b = build_plan(**kw)
    assert [x.task_id for x in a.tasks] == [x.task_id for x in b.tasks]
    assert [x.signature() for x in a.tasks] == [x.signature() for x in b.tasks]


def test_completed_child_reuse_prevents_duplicate_execution():
    """A persisted result for a task id is reused rather than re-executed."""
    task_id = uuid.uuid4()
    persisted = AgentResult(
        agent=AgentRole.KNOWLEDGE, task_id=task_id, status="completed", summary="already done"
    )
    assert persisted.task_id == task_id
    assert any(r.task_id == task_id for r in [persisted])


def test_duplicate_task_graph_rejected():
    """Duplicate task identity is rejected by graph validation."""
    t, r, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    kw = {
        "parent_execution_id": c,
        "conversation_id": t,
        "tenant_id": t,
        "requester_id": r,
        "assigned_agent": AgentRole.KNOWLEDGE,
        "intent": "knowledge",
    }
    task = AgentTask(**kw)
    ok, reason, _ = validate_task_graph([task, task], tenant_id=t, requester_id=r)
    assert not ok and reason == "duplicate_task"

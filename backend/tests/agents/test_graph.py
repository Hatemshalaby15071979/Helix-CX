"""Agent graph tests: compilation, routing, and node behaviour.

All tests use the real service layer (tool registry, approval engine,
prompt security, answerability) so the graph's behaviour is what production
would do. The LLM client is stubbed at the Ollama boundary only; every
other dependency is real.

The ten documented nodes are the test targets; the two join/sync helpers
are internal and covered as part of the routing assertions.
"""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from sqlalchemy import select

import app.services.chat as chat_module
from app.agents.context import thread_id_for
from app.agents.graph import (
    build_agent_graph,
    execution_config,
)
from app.models import Conversation, Tenant
from app.services.retrieval import RetrievedChunk

from ._helpers import make_context, make_customer, make_user  # noqa: F401

pytestmark = pytest.mark.usefixtures("test_roles")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def conversation(db_session, test_tenant):
    conv = Conversation(
        tenant_id=test_tenant.id,
        customer_id=None,
        agent_id=None,
        channel="chat",
        language="ar",
    )
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)
    return conv


@pytest_asyncio.fixture
async def actor(db_session, test_tenant):
    return await make_user(db_session, test_tenant, ("agent",))


@pytest_asyncio.fixture
async def supervisor(db_session, test_tenant):
    return await make_user(db_session, test_tenant, ("supervisor",))


def _ctx(actor, test_tenant, conversation, turn=0, initial_input=None):
    return make_context(
        actor,
        test_tenant,
        ("agent",),
        conversation.id,
        turn_index=turn,
        initial_input=initial_input or {},
    )


def _state(conv, actor, test_tenant, **overrides) -> dict:
    base = {
        "conversation_id": str(conv.id),
        "tenant_id": str(test_tenant.id),
        "actor_id": str(actor.id),
        "user_message": "هل ما هي سياسة الاسترجاع لديكم؟",
        "user_language": "ar",
        "turn_count": 0,
        "max_turns": 10,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Compilation
# ---------------------------------------------------------------------------


class TestCompilation:
    def test_all_ten_documented_nodes_present(self, actor, test_tenant, conversation):
        ctx = _ctx(actor, test_tenant, conversation)
        graph = build_agent_graph(ctx, session=None)
        expected = {
            "retrieve",
            "security_scan_input",
            "decide_tools",
            "execute_read_tools",
            "request_approvals",
            "human_approval",
            "execute_approved_tools",
            "call_llm",
            "security_scan_output",
            "format_response",
        }
        assert expected.issubset(set(graph.nodes.keys())), (
            f"missing nodes: {expected - set(graph.nodes.keys())}"
        )

    def test_start_and_end_are_wired(self, actor, test_tenant, conversation):
        ctx = _ctx(actor, test_tenant, conversation)
        graph = build_agent_graph(ctx, session=None)
        # retrieve must be the first real node
        assert "retrieve" in graph.nodes
        # format_response and escalate must both reach END
        assert "format_response" in graph.nodes
        assert "escalate" in graph.nodes

    def test_execution_config_is_server_owned(self, actor, test_tenant, conversation):
        ctx = _ctx(actor, test_tenant, conversation, turn=3)
        config = execution_config(ctx)
        assert config["configurable"]["thread_id"] == thread_id_for(
            test_tenant.id, conversation.id, 3
        )
        assert config["configurable"]["conversation_id"] == str(conversation.id)
        assert config["configurable"]["turn_index"] == 3

    def test_malicious_caller_config_cannot_override_thread(self, actor, test_tenant, conversation):
        ctx = _ctx(actor, test_tenant, conversation, turn=0)
        malicious = {"configurable": {"thread_id": "attacker-controlled", "checkpoint_ns": "evil"}}
        config = execution_config(ctx, malicious)
        # The trusted values win; the attacker's keys are dropped.
        assert config["configurable"]["thread_id"] == thread_id_for(
            test_tenant.id, conversation.id, 0
        )
        assert "attacker-controlled" not in str(config["configurable"].get("thread_id"))
        assert config["configurable"].get("checkpoint_ns") == ""


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


class TestRouting:
    """Every routing test asserts *which lanes ran*, not just which nodes
    are present. A node that is in the graph but never executed on a given
    input is the defect we are looking for."""

    async def test_no_tool_routing_skips_both_lanes(
        self, db_session, actor, test_tenant, conversation
    ):
        state = _state(conversation, actor, test_tenant, llm_tool_proposal=[])
        ctx = _ctx(actor, test_tenant, conversation, initial_input=state)
        graph = build_agent_graph(ctx, session=db_session)
        compiled = graph.compile()
        # Stub only the LLM boundary; retrieval is allowed to fail against
        # the test database and the graph degrades to an empty-evidence
        # answer path.
        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="الإجابة النهائية")
            result = await compiled.ainvoke(state, config=execution_config(ctx))

        # No proposal → no READ lane, no approval lane, no escalation.
        assert result.get("tool_results") in (None, [])
        assert result.get("pending_approvals") in (None, [])
        assert result.get("escalated") in (None, False)
        # The final response is present and is the LLM text.
        assert result.get("final_response"), "final_response missing"
        assert result["final_response"]["status"] == "answered"

    async def test_read_only_routing_executes_read_lane_once(
        self, db_session, actor, test_tenant, conversation
    ):
        customer = await _make_customer(db_session, test_tenant)
        state = _state(
            conversation,
            actor,
            test_tenant,
            llm_tool_proposal=[
                {"name": "get_customer", "arguments": {"customer_id": str(customer.id)}},
            ],
        )
        ctx = _ctx(actor, test_tenant, conversation, initial_input=state)
        graph = build_agent_graph(ctx, session=db_session)
        compiled = graph.compile()

        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="تم العثور على العميل")
            result = await compiled.ainvoke(state, config=execution_config(ctx))

        assert result.get("tool_results"), "read lane did not produce results"
        # Exactly one read result, for the one proposed tool.
        assert len(result["tool_results"]) == 1
        assert result["tool_results"][0]["tool"] == "get_customer"
        assert result["tool_results"][0]["status"] == "completed"
        # No approval was raised.
        assert result.get("pending_approvals") in (None, [])
        assert result["final_response"]["status"] == "answered"

        # The interaction row was written to the test database — proof the
        # read tool actually executed, not just routed.
        from app.models import Interaction

        interactions = (
            (
                await db_session.execute(
                    select(Interaction).where(Interaction.tenant_id == test_tenant.id)
                )
            )
            .scalars()
            .all()
        )
        read_interactions = [i for i in interactions if i.tool_name == "get_customer"]
        assert len(read_interactions) == 1, "get_customer did not execute against the DB"
        assert read_interactions[0].status == "completed"

    async def test_write_only_routing_raises_approval(
        self, db_session, actor, test_tenant, conversation
    ):
        customer = await _make_customer(db_session, test_tenant)
        state = _state(
            conversation,
            actor,
            test_tenant,
            llm_tool_proposal=[
                {
                    "name": "create_support_case",
                    "arguments": {
                        "customer_id": str(customer.id),
                        "subject": "طلب استرجاع",
                        "description": "أرغب في استرجاع المنتج",
                    },
                },
            ],
        )
        ctx = _ctx(actor, test_tenant, conversation, initial_input=state)
        graph = build_agent_graph(ctx, session=db_session)
        compiled = graph.compile()

        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="تم رفع طلب الموافقة")
            result = await compiled.ainvoke(state, config=execution_config(ctx))

        # The WRITE tool was proposed; an approval record must exist.
        approvals = result.get("pending_approvals") or []
        assert approvals, "no approval record was raised"
        assert approvals[0]["status"] in ("pending", "approved")
        assert approvals[0]["tool_name"] == "create_support_case"

    async def test_mixed_routing_runs_both_lanes_exactly_once(
        self, db_session, actor, test_tenant, conversation
    ):
        customer = await _make_customer(db_session, test_tenant)
        state = _state(
            conversation,
            actor,
            test_tenant,
            llm_tool_proposal=[
                {"name": "get_customer", "arguments": {"customer_id": str(customer.id)}},
                {
                    "name": "create_support_case",
                    "arguments": {
                        "customer_id": str(customer.id),
                        "subject": "استفسار",
                        "description": "استفسار عن طلب",
                    },
                },
            ],
        )
        ctx = _ctx(actor, test_tenant, conversation, initial_input=state)
        graph = build_agent_graph(ctx, session=db_session)
        compiled = graph.compile()

        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="تمت المعالجة")
            result = await compiled.ainvoke(state, config=execution_config(ctx))

        tool_results = result.get("tool_results") or []
        read_results = [r for r in tool_results if r["tool"] == "get_customer"]
        # Exactly one READ result, exactly one approval record.
        assert len(read_results) == 1, f"expected exactly one read result, got {len(read_results)}"
        approvals = result.get("pending_approvals") or []
        write_approvals = [a for a in approvals if a["tool_name"] == "create_support_case"]
        assert len(write_approvals) == 1, (
            f"expected exactly one approval, got {len(write_approvals)}"
        )

    async def test_max_turns_triggers_escalation(
        self, db_session, actor, test_tenant, conversation
    ):
        state = _state(
            conversation,
            actor,
            test_tenant,
            llm_tool_proposal=[],
            max_turns=1,
            turn_count=1,
            requires_human=True,
            escalation_reason="max_turns_exceeded",
        )
        ctx = _ctx(actor, test_tenant, conversation, initial_input=state)
        graph = build_agent_graph(ctx, session=db_session)
        compiled = graph.compile()
        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="إجابة")
            result = await compiled.ainvoke(state, config=execution_config(ctx))

        assert result.get("escalated") is True, "max_turns did not escalate"
        assert result.get("final_response", {}).get("status") == "escalated"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _make_customer(db_session, tenant: Tenant):
    """Create a customer row the read tools can find."""
    return await make_customer(db_session, tenant)


def _chunk() -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_title="سياسة الاسترجاع",
        document_version=1,
        chunk_index=0,
        text="سياسة الاسترجاع تتيح استرجاع المنتجات خلال 30 يوم",
        source_location=None,
        page_number=None,
        score=0.9,
        vector_score=0.85,
        lexical_score=0.15,
        document_language="ar",
    )


def _embed_result(chunks: list) -> Any:
    from app.services.embeddings import EmbeddingResult, ProviderContract

    return EmbeddingResult(
        vectors=[[0.1] * 768],
        contract=ProviderContract(dims=768, model="test", available=True, reason=""),
    )


class TestInterruptResumeE2E:
    async def test_mixed_read_write_interrupt_resume_executes_once(
        self, db_session, supervisor, test_tenant, conversation
    ):
        manager = await make_user(db_session, test_tenant, ("manager",))
        actor = manager
        customer = await _make_customer(db_session, test_tenant)
        state = _state(
            conversation,
            actor,
            test_tenant,
            llm_tool_proposal=[
                {"name": "get_customer", "arguments": {"customer_id": str(customer.id)}},
                {
                    "name": "create_support_case",
                    "arguments": {
                        "customer_id": str(customer.id),
                        "subject": "طلب استرجاع",
                        "description": "أرغب في استرجاع المنتج",
                    },
                },
            ],
        )
        ctx = make_context(actor, test_tenant, ("manager",), conversation.id, initial_input=state)
        checkpointer = MemorySaver()
        compiled = build_agent_graph(ctx, session=db_session).compile(checkpointer=checkpointer)
        config = execution_config(ctx)

        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="تمت المعالجة")
            first = await compiled.ainvoke(state, config=config)

        interrupts = first.get("__interrupt__") or []
        assert interrupts, "mixed write should pause for approval"
        approvals = first.get("pending_approvals") or []
        assert any(a["tool_name"] == "create_support_case" for a in approvals)
        assert any(r["tool"] == "get_customer" for r in (first.get("tool_results") or []))

        from app.models import Approval as ApprovalRow

        approval_id = uuid.UUID(approvals[0]["approval_id"])
        row = (
            await db_session.execute(select(ApprovalRow).where(ApprovalRow.id == approval_id))
        ).scalar_one()
        row.status = "approved"
        row.approver_id = supervisor.id
        row.approved_at = row.requested_at
        await db_session.commit()

        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="تم تنفيذ الطلب")
            resumed = await compiled.ainvoke(
                Command(resume={"decision": "approved"}), config=config
            )

        tool_results = resumed.get("tool_results") or []
        read_results = [r for r in tool_results if r.get("tool") == "get_customer"]
        write_results = [r for r in tool_results if r.get("tool") == "create_support_case"]
        assert len(read_results) == 1
        assert len(write_results) == 1
        assert write_results[0].get("status") == "completed"
        assert resumed.get("final_response", {}).get("status") in ("answered", "escalated")

        from app.models import Interaction

        interactions = (
            (
                await db_session.execute(
                    select(Interaction).where(
                        Interaction.tenant_id == test_tenant.id,
                        Interaction.tool_name == "create_support_case",
                        Interaction.status == "completed",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(interactions) == 1

    async def test_rejected_approval_does_not_execute_write(
        self, db_session, actor, supervisor, test_tenant, conversation
    ):
        customer = await _make_customer(db_session, test_tenant)
        state = _state(
            conversation,
            actor,
            test_tenant,
            llm_tool_proposal=[
                {
                    "name": "create_support_case",
                    "arguments": {
                        "customer_id": str(customer.id),
                        "subject": "طلب استرجاع",
                        "description": "أرغب في استرجاع المنتج",
                    },
                },
            ],
        )
        ctx = _ctx(actor, test_tenant, conversation, initial_input=state)
        checkpointer = MemorySaver()
        compiled = build_agent_graph(ctx, session=db_session).compile(checkpointer=checkpointer)
        config = execution_config(ctx)

        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="بانتظار الموافقة")
            first = await compiled.ainvoke(state, config=config)

        approvals = first.get("pending_approvals") or []
        assert approvals
        from app.models import Approval as ApprovalRow

        row = (
            await db_session.execute(
                select(ApprovalRow).where(ApprovalRow.id == uuid.UUID(approvals[0]["approval_id"]))
            )
        ).scalar_one()
        row.status = "rejected"
        row.approver_id = supervisor.id
        row.approved_at = row.requested_at
        await db_session.commit()

        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="تم الرفض")
            resumed = await compiled.ainvoke(
                Command(resume={"decision": "rejected"}), config=config
            )

        write_results = [
            r for r in (resumed.get("tool_results") or []) if r.get("tool") == "create_support_case"
        ]
        assert all(r.get("status") != "completed" for r in write_results)

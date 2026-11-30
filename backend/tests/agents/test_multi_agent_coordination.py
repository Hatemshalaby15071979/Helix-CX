"""Phase 4.4 coordination, arbitration, lifecycle and evaluation tests."""

from __future__ import annotations

import uuid

import pytest

from app.agents.arbitration import arbitrate
from app.agents.contracts import (
    AgentResult,
    AgentRole,
    AgentTask,
    EvidenceRef,
    FailurePolicy,
    TaskLifecycleState,
)
from app.agents.planning import validate_task_graph
from app.agents.supervisor import classify_intent, detect_language


def _task(tenant_id, requester_id, agent=AgentRole.KNOWLEDGE, *, deps=(), **over):
    data = {
        "parent_execution_id": uuid.uuid4(),
        "conversation_id": uuid.uuid4(),
        "tenant_id": tenant_id,
        "requester_id": requester_id,
        "assigned_agent": agent,
        "intent": "knowledge",
        "validated_input": {"message": "q"},
        "approved_capabilities": frozenset(),
        "depends_on": tuple(deps),
    }
    data.update(over)
    return AgentTask(**data)


# --- Dependency graph validation ------------------------------------------


def test_independent_tasks_form_one_wave():
    t, r = uuid.uuid4(), uuid.uuid4()
    a, b = _task(t, r), _task(t, r, agent=AgentRole.CRM)
    ok, reason, waves = validate_task_graph([a, b], tenant_id=t, requester_id=r)
    assert ok and reason is None
    assert len(waves) == 1 and len(waves[0]) == 2


def test_dependent_tasks_form_two_waves():
    t, r = uuid.uuid4(), uuid.uuid4()
    a = _task(t, r)
    b = _task(t, r, agent=AgentRole.CUSTOMER_SUPPORT, deps=(a.task_id,))
    ok, reason, waves = validate_task_graph([a, b], tenant_id=t, requester_id=r)
    assert ok and len(waves) == 2


def test_circular_dependency_rejected():
    t, r = uuid.uuid4(), uuid.uuid4()
    aid, bid = uuid.uuid4(), uuid.uuid4()
    a = _task(t, r, deps=(bid,))
    a.task_id = aid
    b = _task(t, r, agent=AgentRole.CRM, deps=(aid,))
    b.task_id = bid
    ok, reason, _ = validate_task_graph([a, b], tenant_id=t, requester_id=r)
    assert not ok and reason == "circular_dependency"


def test_self_dependency_rejected():
    t, r = uuid.uuid4(), uuid.uuid4()
    a = _task(t, r)
    a.depends_on = (a.task_id,)
    ok, reason, _ = validate_task_graph([a], tenant_id=t, requester_id=r)
    assert not ok and reason == "self_dependency"


def test_unknown_dependency_and_agent_rejected():
    t, r = uuid.uuid4(), uuid.uuid4()
    a = _task(t, r, deps=(uuid.uuid4(),))
    ok, reason, _ = validate_task_graph([a], tenant_id=t, requester_id=r)
    assert not ok and reason == "unknown_dependency"
    b = _task(t, r, agent=AgentRole.SUPERVISOR)
    ok, reason, _ = validate_task_graph([b], tenant_id=t, requester_id=r)
    assert not ok and reason == "unknown_agent"


def test_identity_mismatch_and_write_capability_rejected():
    t, r = uuid.uuid4(), uuid.uuid4()
    a = _task(t, uuid.uuid4())
    ok, reason, _ = validate_task_graph([a], tenant_id=t, requester_id=r)
    assert not ok and reason == "identity_mismatch"
    b = _task(t, r, approved_capabilities=frozenset({"customer:write"}))
    ok, reason, _ = validate_task_graph([b], tenant_id=t, requester_id=r)
    assert not ok and reason == "write_capability_forbidden"


def test_depth_limit_enforced():
    t, r = uuid.uuid4(), uuid.uuid4()
    tasks = []
    prev = None
    for i in range(4):
        task = _task(
            t,
            r,
            agent=AgentRole.CRM if i % 2 else AgentRole.KNOWLEDGE,
            deps=(prev,) if prev else (),
        )
        tasks.append(task)
        prev = task.task_id
    ok, reason, _ = validate_task_graph(tasks, tenant_id=t, requester_id=r, max_depth=2)
    assert not ok and reason == "dependency_depth_exceeded"


# --- Arbitration -----------------------------------------------------------


def test_arbitration_deduplicates_and_keeps_facts_separate():
    chunk = uuid.uuid4()
    ref = EvidenceRef(chunk_id=chunk, document_id=uuid.uuid4(), document_title="p", excerpt="x")
    r1 = AgentResult(
        agent=AgentRole.KNOWLEDGE,
        task_id=uuid.uuid4(),
        status="completed",
        evidence_refs=[ref],
        citation_refs=[chunk],
        summary="generated A",
    )
    r2 = AgentResult(
        agent=AgentRole.CRM,
        task_id=uuid.uuid4(),
        status="completed",
        evidence_refs=[ref],
        citation_refs=[chunk],
        summary="generated B",
    )
    arb = arbitrate([r1, r2], valid_citation_ids={chunk})
    assert len(arb.evidence_refs) == 1
    assert len(arb.citation_refs) == 1
    assert len(arb.summaries) == 2


def test_arbitration_rejects_fabricated_citations():
    fake = uuid.uuid4()
    r = AgentResult(
        agent=AgentRole.KNOWLEDGE,
        task_id=uuid.uuid4(),
        status="completed",
        citation_refs=[fake],
        summary="invented",
    )
    arb = arbitrate([r], valid_citation_ids=set())
    assert arb.citation_refs == []


def test_arbitration_marks_conflicting_evidence():
    doc = uuid.uuid4()
    a = EvidenceRef(chunk_id=uuid.uuid4(), document_id=doc, document_title="p", excerpt="14 days")
    b = EvidenceRef(chunk_id=uuid.uuid4(), document_id=doc, document_title="p", excerpt="30 days")
    r1 = AgentResult(
        agent=AgentRole.KNOWLEDGE, task_id=uuid.uuid4(), status="completed", evidence_refs=[a]
    )
    r2 = AgentResult(
        agent=AgentRole.KNOWLEDGE, task_id=uuid.uuid4(), status="completed", evidence_refs=[b]
    )
    arb = arbitrate([r1, r2])
    assert str(doc) in arb.unresolved_conflicts


# --- Lifecycle / scheduling ------------------------------------------------


@pytest.mark.usefixtures("test_roles")
@pytest.mark.asyncio
async def test_required_failure_cancels_dependent(db_session, test_tenant):
    from app.agents.scheduler import execute_plan
    from tests.agents._helpers import make_context, make_user

    actor = await make_user(db_session, test_tenant, ("manager",))
    ctx = make_context(actor, test_tenant, ("manager",), uuid.uuid4())
    a = _task(ctx.tenant_id, ctx.user_id, agent=AgentRole.KNOWLEDGE)
    b = _task(
        ctx.tenant_id,
        ctx.user_id,
        agent=AgentRole.CUSTOMER_SUPPORT,
        deps=(a.task_id,),
        requires_outputs=(a.task_id,),
    )
    with __import__("unittest.mock", fromlist=["patch"]).patch(
        "app.agents.specialists.run_specialist",
        __import__("unittest.mock", fromlist=["AsyncMock"]).AsyncMock(
            side_effect=RuntimeError("provider down")
        ),
    ):
        results, reason, events = await execute_plan(ctx, db_session, [a, b])
    assert reason is None
    assert any("cancelled" in e for e in events)
    assert b.lifecycle_state == TaskLifecycleState.CANCELLED


@pytest.mark.usefixtures("test_roles")
@pytest.mark.asyncio
async def test_optional_failure_does_not_cancel_siblings(db_session, test_tenant):
    from app.agents.scheduler import execute_plan
    from tests.agents._helpers import make_context, make_user

    actor = await make_user(db_session, test_tenant, ("manager",))
    ctx = make_context(actor, test_tenant, ("manager",), uuid.uuid4())
    a = _task(ctx.tenant_id, ctx.user_id, failure_policy=FailurePolicy.OPTIONAL)
    b = _task(ctx.tenant_id, ctx.user_id, agent=AgentRole.CRM)
    with __import__("unittest.mock", fromlist=["patch"]).patch(
        "app.agents.specialists.run_specialist",
        __import__("unittest.mock", fromlist=["AsyncMock"]).AsyncMock(
            side_effect=RuntimeError("provider down")
        ),
    ):
        results, reason, events = await execute_plan(ctx, db_session, [a, b])
    assert not any("cancelled" in e for e in events)
    assert b.lifecycle_state in {
        TaskLifecycleState.COMPLETED,
        TaskLifecycleState.RETRY,
        TaskLifecycleState.FAILED,
    }


# --- Evaluation harness ----------------------------------------------------


def test_deterministic_evaluation_runs_offline():
    from evaluation.multi_agent.runner import run

    report = run("deterministic")
    assert report["mode"] == "deterministic"
    assert report["provider_calls"] == 0
    assert report["cases"] >= 10
    assert 0.0 <= report["intent"]["accuracy"] <= 1.0
    assert "ci95" in report["intent"]


def test_real_provider_evaluation_is_externally_blocked():
    from evaluation.multi_agent.runner import run

    report = run("real_provider")
    assert report["provider_calls"] == 0
    assert report["status"] in {"externally_blocked", "ok"}  # never fabricated


def test_bilingual_corpus_classification():
    from evaluation.multi_agent.runner import load_corpus

    corpus = load_corpus()
    assert any(c["language"] == "ar" for c in corpus)
    assert any(c["language"] == "en" for c in corpus)
    assert any(c["language"] == "mixed" for c in corpus)
    for case in corpus:
        assert classify_intent(case["message"]) in {
            "knowledge",
            "crm_inquiry",
            "general_support",
            "complaint",
            "combined",
        }
        assert detect_language(case["message"]) in {"ar", "en"}

"""Dependency-aware specialist scheduler (P4.4.3/P4.4.5).

Independent READ tasks may run concurrently with separate AsyncSessions.
Dependent tasks wait for prerequisites. WRITE work is never parallelized here;
it stays in the Phase 4.2 governed approval/outbox path.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.contracts import (
    AgentResult,
    AgentTask,
    FailurePolicy,
    TaskLifecycleState,
)
from app.agents.planning import validate_task_graph
from app.services.audit import record_event

MAX_PARALLEL_SPECIALISTS = 2


def _parallel_safe(session: AsyncSession) -> bool:
    """Parallel child sessions require PG AND a real (non-StaticPool) pool."""
    try:
        bind = session.bind  # type: ignore[union-attr]
        if bind.dialect.name != "postgresql":
            return False
        pool_cls = type(getattr(bind, "pool", None)).__name__
        if pool_cls == "StaticPool":
            return False  # one shared connection cannot back concurrent transactions
        return True
    except Exception:
        return False


async def _run_one(
    task: AgentTask,
    context,
    session_factory,
    prior_results: list[AgentResult],
    *,
    own_session: bool,
) -> AgentResult:
    """Run a single bounded specialist task with timeout and retry."""
    from app.agents.specialists import run_specialist

    async def attempt(sess: AsyncSession) -> AgentResult:
        return await run_specialist(task, context, sess, prior_results=prior_results)

    for attempt_no in range(1, task.max_attempts + 1):
        try:
            if own_session:
                async with session_factory() as child:
                    from app.db.tenant_context import set_tenant_context

                    await set_tenant_context(child, str(context.tenant_id))
                    result = await asyncio.wait_for(
                        attempt(child), timeout=task.deadline_seconds
                    )
            else:
                result = await asyncio.wait_for(
                    attempt(session_factory), timeout=task.deadline_seconds
                )
            result.task_id = task.task_id
            task.lifecycle_state = TaskLifecycleState.COMPLETED
            task.attempts = attempt_no
            return result
        except (TimeoutError, asyncio.TimeoutError):
            task.lifecycle_state = TaskLifecycleState.EXPIRED
            task.last_error_code = "timeout"
            if task.failure_policy != FailurePolicy.RETRYABLE:
                break
        except Exception as exc:  # noqa: BLE001 - stable code only
            task.lifecycle_state = TaskLifecycleState.FAILED
            task.last_error_code = type(exc).__name__
            if task.failure_policy != FailurePolicy.RETRYABLE:
                break
        if attempt_no < task.max_attempts:
            task.lifecycle_state = TaskLifecycleState.RETRY
            await asyncio.sleep(0.05 * attempt_no)  # bounded backoff

    from app.agents.contracts import AgentErrorCode, AgentError
    from app.agents.supervisor import failed_result
    from app.observability.metrics import AGENT_COORDINATION

    AGENT_COORDINATION.labels(event="retry_exhausted").inc()
    failed = failed_result(task, AgentErrorCode.PROVIDER_ERROR, "specialist unavailable")
    failed.error = AgentError(code=AgentErrorCode.PROVIDER_ERROR, detail=task.last_error_code or "failed")
    return failed


async def execute_plan(
    context,
    session: AsyncSession,
    tasks: list[AgentTask],
    prior_results: list[AgentResult] | None = None,
) -> tuple[list[AgentResult], str | None, list[str]]:
    """Execute a validated plan. Returns (results, rejection_reason, events)."""
    valid, reason, waves = validate_task_graph(
        tasks, tenant_id=context.tenant_id, requester_id=context.user_id
    )
    if not valid:
        return [], reason, []

    by_id = {t.task_id: t for t in tasks}
    results: list[AgentResult] = list(prior_results or [])
    events: list[str] = []
    failed_required: set[uuid.UUID] = set()

    for wave in waves:
        runnable: list[AgentTask] = []
        for tid in wave:
            task = by_id[tid]
            deps = set(task.depends_on)
            if deps & failed_required:
                task.lifecycle_state = TaskLifecycleState.CANCELLED
                events.append(f"cancelled:{task.assigned_agent}")
                continue
            task.lifecycle_state = TaskLifecycleState.READY
            runnable.append(task)

        if not runnable:
            continue

        parallel = (
            len(runnable) > 1
            and all(t.is_read_only() for t in runnable)
            and _parallel_safe(session)
        )
        from app.observability.metrics import (
            AGENT_COORDINATION,
            AGENT_PARALLEL_TASKS,
            AGENT_PLANS,
            AGENT_SPECIALIST_INVOCATIONS,
            AGENT_SPECIALIST_LATENCY,
        )

        AGENT_PLANS.labels(outcome="parallel" if parallel else "sequential").inc()
        if parallel:
            factory = async_sessionmaker(session.bind, class_=AsyncSession, expire_on_commit=False)
            AGENT_PARALLEL_TASKS.set(min(len(runnable), MAX_PARALLEL_SPECIALISTS))
            try:
                grouped = [
                    runnable[i:i + MAX_PARALLEL_SPECIALISTS]
                    for i in range(0, len(runnable), MAX_PARALLEL_SPECIALISTS)
                ]
                for group in grouped:
                    outcomes = await asyncio.gather(
                        *[
                            _run_one(task, context, factory, results, own_session=True)
                            for task in group
                        ]
                    )
                    for task, result in zip(group, outcomes):
                        results.append(result)
                        AGENT_SPECIALIST_INVOCATIONS.labels(
                            agent=str(task.assigned_agent), outcome=str(result.status)
                        ).inc()
                        if result.status == "failed" and task.failure_policy == FailurePolicy.REQUIRED:
                            failed_required.add(task.task_id)
                        events.append(f"{task.assigned_agent}:{result.status}")
            finally:
                AGENT_PARALLEL_TASKS.set(0)
        else:
            for task in runnable:
                outcome = await _run_one(task, context, session, results, own_session=False)
                results.append(outcome)
                AGENT_SPECIALIST_INVOCATIONS.labels(
                    agent=str(task.assigned_agent), outcome=str(outcome.status)
                ).inc()
                if outcome.status == "failed" and task.failure_policy == FailurePolicy.REQUIRED:
                    failed_required.add(task.task_id)
                events.append(f"{task.assigned_agent}:{outcome.status}")

    AGENT_COORDINATION.labels(event="plan_completed").inc()
    return results, None, events


__all__ = ["execute_plan", "MAX_PARALLEL_SPECIALISTS"]

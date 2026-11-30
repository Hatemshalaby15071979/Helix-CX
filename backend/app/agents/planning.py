"""Dependency-aware task planning and validation (P4.4.2).

An LLM may propose a dependency graph, but the server validates every field.
Invalid graphs are rejected before any task executes. All plans are bounded.
"""

from __future__ import annotations

import uuid

from app.agents.contracts import (
    AgentRole,
    AgentTask,
    SupervisorPlan,
    TaskLifecycleState,
)

MAX_DEPENDENCY_DEPTH = 3
MAX_PLAN_TASKS = 4
MAX_EXECUTION_BUDGET_SECONDS = 120
SUPPORTED_SPECIALISTS = frozenset(
    {AgentRole.KNOWLEDGE, AgentRole.CRM, AgentRole.CUSTOMER_SUPPORT, AgentRole.ESCALATION}
)
WRITE_CAPABILITY = "customer:write"


def validate_task_graph(
    tasks: list[AgentTask],
    *,
    tenant_id: uuid.UUID,
    requester_id: uuid.UUID,
    max_depth: int = MAX_DEPENDENCY_DEPTH,
    max_tasks: int = MAX_PLAN_TASKS,
    max_budget: int = MAX_EXECUTION_BUDGET_SECONDS,
) -> tuple[bool, str | None, list[list[uuid.UUID]]]:
    """Return (valid, reason, execution_waves). Never raises on untrusted input."""
    if not tasks:
        return False, "empty_plan", []
    if len(tasks) > max_tasks:
        return False, "too_many_tasks", []

    by_id: dict[uuid.UUID, AgentTask] = {}
    for task in tasks:
        if task.assigned_agent not in SUPPORTED_SPECIALISTS:
            return False, "unknown_agent", []
        if task.tenant_id != tenant_id or task.requester_id != requester_id:
            return False, "identity_mismatch", []
        if WRITE_CAPABILITY in task.approved_capabilities:
            return False, "write_capability_forbidden", []
        if task.task_id in by_id:
            return False, "duplicate_task", []
        by_id[task.task_id] = task

    # Dependencies must exist, not be self-references, and use known agents.
    for task in tasks:
        if task.task_id in task.depends_on or task.task_id in task.requires_outputs:
            return False, "self_dependency", []
        for dep in set(task.depends_on) | set(task.requires_outputs):
            if dep not in by_id:
                return False, "unknown_dependency", []

    # Cycle detection (iterative DFS with explicit stack to bound recursion).
    state: dict[uuid.UUID, int] = dict.fromkeys(by_id, 0)  # 0 unvisited, 1 active, 2 done
    for root in by_id:
        if state[root]:
            continue
        stack: list[tuple[uuid.UUID, bool]] = [(root, False)]
        while stack:
            node, leaving = stack.pop()
            if leaving:
                state[node] = 2
                continue
            if state[node] == 1:
                return False, "circular_dependency", []
            if state[node] == 2:
                continue
            state[node] = 1
            stack.append((node, True))
            for dep in by_id[node].depends_on:
                if state[dep] == 1:
                    return False, "circular_dependency", []
                if state[dep] == 0:
                    stack.append((dep, False))

    # Dependency depth = number of sequential waves.
    waves = topological_waves(tasks)
    if len(waves) > max_depth:
        return False, "dependency_depth_exceeded", []
    # Total execution budget: sequential waves + worst-case per-task deadlines.
    estimated = sum(max(t.deadline_seconds for t in tasks) for _ in waves)
    if estimated > max_budget:
        return False, "budget_exceeded", []
    return True, None, waves


def topological_waves(tasks: list[AgentTask]) -> list[list[uuid.UUID]]:
    """Group tasks into dependency waves (same wave = safe to run in parallel)."""
    remaining = {t.task_id: t for t in tasks}
    waves: list[list[uuid.UUID]] = []
    done: set[uuid.UUID] = set()
    while remaining:
        ready = [
            tid
            for tid, task in remaining.items()
            if set(task.depends_on) <= done and set(task.requires_outputs) <= done
        ]
        if not ready:
            # Invalid graph; caller validates first. Emit remaining to avoid a loop.
            waves.append(sorted(remaining))
            break
        # Preserve planner order (do not sort by UUID): specialist order can
        # encode an implicit handoff (e.g. Knowledge before Support).
        waves.append([tid for tid, t in remaining.items() if tid in ready])
        done.update(ready)
        for tid in ready:
            remaining.pop(tid, None)
    return waves


def build_dependency_plan(
    *,
    intent: str,
    language: str,
    tasks: list[AgentTask],
) -> SupervisorPlan:
    """Attach dependencies for the combined workflow and return a bounded plan."""
    crm = next((t for t in tasks if t.assigned_agent == AgentRole.CRM), None)
    knowledge = next((t for t in tasks if t.assigned_agent == AgentRole.KNOWLEDGE), None)
    support = next((t for t in tasks if t.assigned_agent == AgentRole.CUSTOMER_SUPPORT), None)
    if support and knowledge:
        # Support consumes Knowledge evidence; make the dependency explicit so
        # scheduling cannot run it before evidence exists.
        support.depends_on = tuple(dict.fromkeys(support.depends_on + (knowledge.task_id,)))
        support.requires_outputs = tuple(
            dict.fromkeys(support.requires_outputs + (knowledge.task_id,))
        )
    if intent == "combined" and support and crm:
        support.depends_on = tuple(dict.fromkeys(support.depends_on + (crm.task_id,)))
        support.requires_outputs = tuple(dict.fromkeys(support.requires_outputs + (crm.task_id,)))
    for task in tasks:
        task.lifecycle_state = TaskLifecycleState.PENDING
    return SupervisorPlan(intent=intent, language=language, tasks=tasks)


__all__ = [
    "validate_task_graph",
    "topological_waves",
    "build_dependency_plan",
    "MAX_DEPENDENCY_DEPTH",
    "MAX_PLAN_TASKS",
    "SUPPORTED_SPECIALISTS",
]

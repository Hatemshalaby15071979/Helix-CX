"""Multi-agent performance and load harness (P4.5.6).

Measures real in-process timings for planning and scheduler execution against
an isolated PostgreSQL database (parallel) or SQLite (sequential fallback).
External providers are mocked; no latency figures are invented.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
import tracemalloc
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.agents.contracts import AgentResult, AgentRole, AgentTask  # noqa: E402
from app.agents.supervisor import build_plan  # noqa: E402

OUT = Path(__file__).with_name("performance_report.json")


def plan_benchmark(iterations: int = 200) -> dict[str, Any]:
    samples: list[float] = []
    for _ in range(iterations):
        started = time.perf_counter()
        build_plan(
            message="معلومات حسابي وسياسة الاسترجاع", conversation_id=uuid.uuid4(),
            tenant_id=uuid.uuid4(), requester_id=uuid.uuid4(),
            parent_execution_id=uuid.uuid4(),
            principal_permissions=frozenset({"customer:read"}),
        )
        samples.append((time.perf_counter() - started) * 1000)
    return {
        "operation": "supervisor_plan", "iterations": iterations,
        "mean_ms": round(statistics.mean(samples), 4),
        "p50_ms": round(statistics.median(samples), 4),
        "p95_ms": round(sorted(samples)[int(0.95 * len(samples)) - 1], 4),
    }


async def _scheduler_benchmark(url: str | None, *, tasks: int = 20) -> dict[str, Any]:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.agents.context import AgentExecutionContext, thread_id_for
    from app.agents.scheduler import execute_plan
    from app.core.deps import Principal

    is_pg = bool(url and url.startswith("postgresql"))
    engine = create_async_engine(
        url or "sqlite+aiosqlite:///:memory:",
        pool_pre_ping=is_pg,
        connect_args={"check_same_thread": False} if not is_pg else {},
        **({} if is_pg else {"poolclass": __import__("sqlalchemy.pool", fromlist=["StaticPool"]).StaticPool}),
    )
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    timing: dict[str, list[float]] = {"sequential": [], "parallel": []}

    async with maker() as session:
        class _User:  # minimal principal holder; scheduler only reads ids/tenant
            pass

        user = _User()
        user.id = uuid.uuid4()
        user.tenant_id = uuid.uuid4()
        user.active_role_names = ["manager"]
        ctx = AgentExecutionContext(
            principal=Principal(user=user, tenant_id=user.tenant_id, roles=("manager",)),  # type: ignore[arg-type]
            conversation_id=uuid.uuid4(),
            execution_thread=thread_id_for(user.tenant_id, uuid.uuid4(), 0), turn_index=0,
        )

        async def fake_specialist(task, context, sess, prior_results=None):
            await asyncio.sleep(0.01)  # simulated bounded provider work
            return AgentResult(agent=task.assigned_agent, task_id=task.task_id, status="completed")

        from unittest.mock import patch

        with patch("app.agents.specialists.run_specialist", fake_specialist):
            for _ in range(tasks):
                batch = [
                    AgentTask(parent_execution_id=uuid.uuid4(), conversation_id=ctx.conversation_id,
                              tenant_id=ctx.tenant_id, requester_id=ctx.user_id,
                              assigned_agent=AgentRole.KNOWLEDGE, intent="knowledge",
                              validated_input={"message": "q"}, approved_capabilities=frozenset())
                    for _ in range(2)
                ]
                started = time.perf_counter()
                await execute_plan(ctx, session, batch)
                timing["parallel" if is_pg else "sequential"].append(
                    (time.perf_counter() - started) * 1000
                )
    await engine.dispose()

    key = "parallel" if is_pg else "sequential"
    samples = timing[key]
    return {
        "database": "postgresql" if is_pg else "sqlite",
        "mode": key, "batches": tasks, "tasks_per_batch": 2,
        "mean_ms": round(statistics.mean(samples), 3),
        "p95_ms": round(sorted(samples)[int(0.95 * len(samples)) - 1], 3),
        "total_ms": round(sum(samples), 3),
        "note": "Parallel path uses independent AsyncSessions on a real PG pool; SQLite falls back to sequential.",
    }


async def run(provider_url: str | None = None) -> dict[str, Any]:
    tracemalloc.start()
    plan = plan_benchmark()
    sched = await _scheduler_benchmark(provider_url)
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "hardware": {"platform": sys.platform, "python": sys.version.split()[0]},
        "provider_mode": "mocked (no external calls)",
        "planning": plan,
        "scheduling": sched,
        "memory_peak_mb": round(peak / 1024 / 1024, 3),
        "provider_calls": 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-agent performance harness")
    parser.add_argument("--pg-url", default=os.environ.get("TEST_PARALLEL_DATABASE_URL"))
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    report = asyncio.run(run(args.pg_url))
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

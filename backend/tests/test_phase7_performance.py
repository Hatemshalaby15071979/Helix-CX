"""Phase 7 performance baseline (real measurements, no invented SLOs)."""

from __future__ import annotations

import json
import os
import statistics
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, get_password_hash
from app.db import Base, get_session
from app.main import app
from app.models import Conversation, Role, Tenant, User, UserRole
from app.web import CSRF_COOKIE, SESSION_COOKIE

OUT = Path(__file__).resolve().parents[1] / "evaluation" / "phase7_performance_baseline.json"


@pytest.fixture
def env():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def override():
            async with maker() as s:
                yield s

        app.dependency_overrides[get_session] = override
        async with maker() as s:
            r = Role(
                name="manager", description="", is_system_role=True, hierarchy=0, is_active=True
            )
            s.add(r)
            await s.flush()
            t = Tenant(name="p", domain="p.example")
            s.add(t)
            await s.flush()
            u = User(
                email="u@example.com",
                full_name="U",
                password_hash=get_password_hash("x"),
                tenant_id=t.id,
                is_active=True,
            )
            s.add(u)
            await s.flush()
            s.add(UserRole(user_id=u.id, role_id=r.id))
            conv = Conversation(tenant_id=t.id, channel="chat", language="ar")
            s.add(conv)
            await s.commit()
            return {"maker": maker, "tenant": t, "user": u, "conv": conv}

    import asyncio

    data = asyncio.run(setup())
    with TestClient(app) as c:
        token = create_access_token(
            user_id=data["user"].id,
            tenant_id=data["tenant"].id,
            token_version=data["user"].token_version,
            roles=["manager"],
        )
        c.cookies.set(SESSION_COOKIE, token)
        c.cookies.set(CSRF_COOKIE, "csrf")
        yield c, data
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def test_performance_baseline(env):
    """Measure real timings over repeated requests; report as baselines."""
    client, data = env
    samples: dict[str, list[float]] = {
        "workspace_page": [],
        "approvals_page": [],
        "supervisor_page": [],
        "conversation_fragment": [],
        "voice_ticket_issue": [],
    }

    def timed(key, fn, n=10):
        for _ in range(n):
            started = time.perf_counter()
            r = fn()
            samples[key].append((time.perf_counter() - started) * 1000)
            assert r.status_code in {200, 201}, f"{key}: {r.status_code}"

    timed("workspace_page", lambda: client.get("/workspace"))
    timed("approvals_page", lambda: client.get("/approvals"))
    timed("supervisor_page", lambda: client.get("/supervisor"))
    timed(
        "conversation_fragment", lambda: client.get(f"/workspace/conversations/{data['conv'].id}")
    )

    sid = None
    r = client.post(
        "/voice/sessions/create",
        params={"conversation_id": str(data["conv"].id)},
        headers={"X-CSRF-Token": "csrf"},
    )
    if r.status_code in {200, 201}:
        sid = r.json()["id"]
        for _ in range(10):
            started = time.perf_counter()
            tr = client.post("/api/v1/voice/connection-ticket", json={"voice_session_id": sid})
            samples["voice_ticket_issue"].append((time.perf_counter() - started) * 1000)
            assert tr.status_code == 200

    report = {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "provider_mode": "mocked/unavailable (no external provider calls)",
        "database": "sqlite in-memory (TestClient)",
        "measurements": {
            k: {
                "samples": len(v),
                "mean_ms": round(statistics.mean(v), 3) if v else None,
                "p95_ms": round(sorted(v)[int(0.95 * len(v)) - 1], 3) if v else None,
            }
            for k, v in samples.items()
        },
        "note": "Baseline only; no production SLO asserted.",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    # The baseline is committed evidence (Phase 7): rewrite it only on an
    # explicit operator request, never as a side effect of running the suite.
    if os.environ.get("UPDATE_PERF_BASELINE") == "1":
        OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    else:
        assert OUT.exists(), "baseline artifact missing; run with UPDATE_PERF_BASELINE=1"
    assert all(sample for sample in samples.values())
    print(json.dumps(report["measurements"], indent=2))

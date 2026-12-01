"""Health check endpoints.

Liveness answers only "is this process alive"; readiness answers "can this
instance serve traffic right now" and is allowed to fail when a dependency is
down. The two are deliberately separate so an orchestrator can restart a dead
process without restarting every replica during a database or Redis outage.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import redis as redis_lib
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import AsyncSessionLocal, get_session
from app.models.tenant import Tenant
from app.services.throttling import verify_redis_available

health_router = APIRouter()

# Readiness must never hang a load-balancer poll. Every dependency probe is
# bounded by this timeout (and the provider probe has its own short client
# timeout), so the worst-case readiness latency is bounded as well.
READINESS_TIMEOUT_SECONDS = 2.0


def _now() -> str:
    return datetime.now(UTC).isoformat()


@health_router.get("/health")
async def health_check() -> dict[str, Any]:
    """Basic health check endpoint (backward compatible)."""
    return {
        "status": "healthy",
        "timestamp": _now(),
        "version": "1.0.0",
    }


@health_router.get("/health/live")
async def liveness_check() -> dict[str, Any]:
    """Liveness: process-level only. Never inspects a dependency."""
    return {"status": "alive", "timestamp": _now()}


async def check_database() -> None:
    """Run a bounded SELECT 1 against the primary database."""
    async with AsyncSessionLocal() as session:
        await asyncio.wait_for(session.execute(text("SELECT 1")), timeout=READINESS_TIMEOUT_SECONDS)


async def check_redis() -> None:
    """Ping Redis with a bounded timeout."""
    await verify_redis_available(timeout=READINESS_TIMEOUT_SECONDS)


async def check_provider() -> None:
    """Require the configured embedding and chat providers to be usable."""
    from app.services.chat import probe_chat_model
    from app.services.embeddings import OllamaEmbeddingClient

    await asyncio.wait_for(
        OllamaEmbeddingClient(timeout=READINESS_TIMEOUT_SECONDS).probe(),
        timeout=READINESS_TIMEOUT_SECONDS,
    )
    state = await asyncio.wait_for(
        probe_chat_model(timeout=READINESS_TIMEOUT_SECONDS),
        timeout=READINESS_TIMEOUT_SECONDS,
    )
    if not state.get("available"):
        raise RuntimeError("configured chat model is unavailable")


async def _probe(name: str, coro: Any) -> dict[str, str]:
    """Run one dependency probe; never leak its exception text to clients."""
    try:
        await coro
    except Exception:
        return {"status": "unhealthy", "detail": f"{name} unavailable"}
    return {"status": "healthy", "detail": "ok"}


@health_router.get("/health/ready")
async def readiness_check() -> JSONResponse:
    """Readiness: 503 when the DB, Redis or a required provider is unavailable."""
    results = await asyncio.gather(
        _probe("database", check_database()),
        _probe("redis", check_redis()),
        _probe("provider", check_provider()),
    )
    dependencies = dict(zip(("database", "redis", "provider"), results, strict=True))
    ready = all(item["status"] == "healthy" for item in dependencies.values())
    body = {
        "status": "ready" if ready else "unready",
        "timestamp": _now(),
        "dependencies": dependencies,
    }
    return JSONResponse(status_code=200 if ready else 503, content=body)


@health_router.get("/health/database")
async def database_health_check(session: AsyncSession = Depends(get_session)) -> Any:
    """Database health check endpoint (shape unchanged; 503 when unhealthy)."""
    try:
        result = await session.execute(select(Tenant.id).limit(1))
        _ = result.first()
        return {
            "status": "healthy",
            "database": "connected",
            "timestamp": _now(),
        }
    except Exception:
        # Do not leak database internals / error details to clients.
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "database": "disconnected",
                "timestamp": _now(),
            },
        )


@health_router.get("/health/redis")
async def redis_health_check() -> Any:
    """Redis health check endpoint (shape unchanged; 503 when unhealthy)."""
    try:
        await verify_redis_available()
        return {
            "status": "healthy",
            "redis": "connected",
            "timestamp": _now(),
        }
    except (redis_lib.RedisError, TimeoutError, TypeError):
        # Do not leak connection details / error text to clients.
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "redis": "disconnected",
                "timestamp": _now(),
            },
        )

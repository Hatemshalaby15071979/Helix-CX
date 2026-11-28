"""Health check endpoints."""

from datetime import UTC, datetime
from typing import Any

import redis as redis_lib
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models.tenant import Tenant
from app.services.throttling import verify_redis_available

health_router = APIRouter()


@health_router.get("/health")
async def health_check() -> dict[str, Any]:
    """Basic health check endpoint."""
    return {
        "status": "healthy",
        "timestamp": datetime.now(UTC).isoformat(),
        "version": "1.0.0",
    }


@health_router.get("/health/database")
async def database_health_check(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Database health check endpoint."""
    try:
        # Simple query to verify database connection
        result = await session.execute(select(Tenant.id).limit(1))
        _ = result.first()
        return {
            "status": "healthy",
            "database": "connected",
            "timestamp": datetime.now(UTC).isoformat(),
        }
    except Exception as e:
        return {
            "status": "unhealthy",
            "database": "disconnected",
            # Do not leak database internals / error details to clients.
            "timestamp": datetime.now(UTC).isoformat(),
        }


@health_router.get("/health/redis")
async def redis_health_check() -> dict[str, Any]:
    """Redis health check endpoint."""
    try:
        await verify_redis_available()
        return {
            "status": "healthy",
            "redis": "connected",
            "timestamp": datetime.now(UTC).isoformat(),
        }
    except redis_lib.RedisError as e:
        return {
            "status": "unhealthy",
            "redis": "disconnected",
            # Do not leak connection details / error text to clients.
            "timestamp": datetime.now(UTC).isoformat(),
        }

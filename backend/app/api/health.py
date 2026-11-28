"""Health check endpoints."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models.tenant import Tenant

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
            "error": str(e),
            "timestamp": datetime.now(UTC).isoformat(),
        }

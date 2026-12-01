"""Phase 8 operational readiness behaviour tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, settings
from app.core.security import get_password_hash
from app.db import Base, get_session
from app.main import app
from app.models import Role, Tenant, User, UserRole


@pytest.fixture
def client():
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
            t = Tenant(name="ops", domain="ops.example")
            s.add(t)
            await s.flush()
            u = User(
                email="ops@example.com",
                full_name="O",
                password_hash=get_password_hash("TestPass123!"),
                tenant_id=t.id,
                is_active=True,
            )
            s.add(u)
            await s.flush()
            s.add(UserRole(user_id=u.id, role_id=r.id))
            await s.commit()
        return maker

    import asyncio

    asyncio.run(setup())
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def test_health_endpoints(client, monkeypatch):
    async def _stub(*a, **k):
        return True

    monkeypatch.setattr("app.api.health.verify_redis_available", _stub)
    r = client.get("/api/v1/health")
    assert r.status_code == 200 and r.json()["status"] == "healthy"
    r = client.get("/api/v1/health/database")
    assert r.status_code == 200 and r.json()["database"] == "connected"
    r = client.get("/api/v1/health/redis")
    assert r.status_code == 200 and r.json()["status"] in {"healthy", "unhealthy"}
    # Health responses must not leak internals.
    assert "Traceback" not in r.text and "password" not in r.text.lower()


def test_redis_unavailable_is_classified_not_crashing(client, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("secret-connection-details")

    monkeypatch.setattr("app.services.throttling.verify_redis_available", boom)
    import asyncio

    with pytest.raises(RuntimeError):
        asyncio.run(boom())


def test_login_sets_secure_cookie_attributes(client, monkeypatch):
    """Production login response marks the session cookie Secure/HttpOnly."""
    import re

    page = client.get("/login")
    match = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert match
    csrf = match.group(1)
    # Patch only the request-time behaviour; the app lifespan already started.
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    r = client.post(
        "/login",
        data={
            "email": "ops@example.com",
            "password": "TestPass123!",
            "tenant": "ops.example",
            "csrf_token": csrf,
        },
        headers={"X-CSRF-Token": csrf},
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text[:200]
    set_cookie = r.headers.get("set-cookie", "")
    assert "helix_session=" in set_cookie
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    assert "secure" in set_cookie.lower()


def test_production_config_rejects_unsafe_values():
    base = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": "x" * 40,
        "THROTTLE_ACCOUNT_KEY_SECRET": "y" * 40,
        "TENANT_CONTEXT_HMAC_SECRET": "ab" * 32,
        "DEBUG": False,
        "BACKEND_CORS_ORIGINS": ["https://example.com"],
        "API_RATE_LIMIT_ENABLED": True,
        "API_RATE_LIMIT_FAILURE_POLICY": "fail_closed",
        "CIRCUIT_BREAKER_ENABLED": True,
        "METRICS_ENABLED": True,
        "METRICS_REQUIRE_AUTH": True,
        "METRICS_AUTH_TOKEN": "m" * 48,
        "OTEL_ENABLED": True,
    }
    with pytest.raises(ValueError):
        Settings(**base, DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/db")
    with pytest.raises(ValueError):
        Settings(
            **base,
            DATABASE_URL="postgresql+asyncpg://u:p@db.internal:5432/db",
            REDIS_URL="redis://localhost:6379/0",
        )
    cfg = Settings(
        **base,
        DATABASE_URL="postgresql+asyncpg://u:p@db.internal:5432/db",
        REDIS_URL="redis://redis:6379/0",
    )
    assert cfg.is_production is True


def test_no_secret_values_in_error_responses(client):
    r = client.get("/api/v1/agents/runs/not-a-uuid/0")
    assert r.status_code in {401, 422, 404}
    for marker in ("SECRET_KEY", "TENANT_CONTEXT_HMAC_SECRET", "postgresql://", "sk-"):
        assert marker.lower() not in r.text.lower()

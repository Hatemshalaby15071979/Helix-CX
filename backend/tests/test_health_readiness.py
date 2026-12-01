"""G5: liveness, readiness and the backward-compatible per-dependency probes.

The probes are patched at the boundary so these tests prove endpoint behaviour
without requiring live infrastructure; the live behaviour is proven by the
stub-provider smoke stack.
"""

from __future__ import annotations

import pytest
import redis as redis_lib
from httpx import ASGITransport, AsyncClient

from app.api import health as health_module
from app.db import get_session
from app.main import app


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


async def _ok() -> None:
    return None


async def _down() -> None:
    raise RuntimeError("secret internal detail must not reach the client")


def _patch_probes(monkeypatch, *, database=True, redis=True, provider=True):
    monkeypatch.setattr(health_module, "check_database", _ok if database else _down)
    monkeypatch.setattr(health_module, "check_redis", _ok if redis else _down)
    monkeypatch.setattr(health_module, "check_provider", _ok if provider else _down)


class TestLiveness:
    async def test_live_is_always_200_even_when_all_dependencies_fail(self, client, monkeypatch):
        def forbidden(*args, **kwargs):
            raise AssertionError("liveness must not inspect a dependency")

        monkeypatch.setattr(health_module, "check_database", forbidden)
        monkeypatch.setattr(health_module, "check_redis", forbidden)
        monkeypatch.setattr(health_module, "check_provider", forbidden)

        response = await client.get("/api/v1/health/live")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "alive"
        assert "timestamp" in body
        assert "dependencies" not in body

    async def test_live_bypasses_the_fail_closed_rate_limiter(self, client, monkeypatch):
        from app.core.config import settings
        from app.services import throttling

        monkeypatch.setattr(settings, "API_RATE_LIMIT_ENABLED", True)

        def broken_redis():
            raise redis_lib.ConnectionError("redis down")

        monkeypatch.setattr(throttling, "_get_redis_client", broken_redis)

        live = await client.get("/api/v1/health/live")
        assert live.status_code == 200
        # Control: the limiter is still active and fail-closed elsewhere.
        business = await client.get("/api/v1/customers")
        assert business.status_code == 503
        assert business.json() == {"detail": "Rate limiting temporarily unavailable"}


class TestReadiness:
    async def test_ready_is_200_when_all_probes_pass(self, client, monkeypatch):
        _patch_probes(monkeypatch)

        response = await client.get("/api/v1/health/ready")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ready"
        assert body["dependencies"] == {
            "database": {"status": "healthy", "detail": "ok"},
            "redis": {"status": "healthy", "detail": "ok"},
            "provider": {"status": "healthy", "detail": "ok"},
        }

    @pytest.mark.parametrize("failed", ["database", "redis", "provider"])
    async def test_ready_is_503_with_per_dependency_detail(self, client, monkeypatch, failed):
        _patch_probes(monkeypatch, **{failed: False})

        response = await client.get("/api/v1/health/ready")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "unready"
        assert body["dependencies"][failed] == {
            "status": "unhealthy",
            "detail": f"{failed} unavailable",
        }
        for name in ("database", "redis", "provider"):
            if name != failed:
                assert body["dependencies"][name]["status"] == "healthy"
        # The underlying exception text is never echoed to callers.
        assert "secret internal detail" not in response.text

    async def test_ready_uses_short_redis_timeout(self, client, monkeypatch):
        original_check_redis = health_module.check_redis
        _patch_probes(monkeypatch)
        # Let the real check_redis run so the timeout argument is observable.
        monkeypatch.setattr(health_module, "check_redis", original_check_redis)
        seen: dict[str, float] = {}

        async def spy(timeout: float = 3.0) -> None:
            seen["timeout"] = timeout

        monkeypatch.setattr(health_module, "verify_redis_available", spy)

        response = await client.get("/api/v1/health/ready")
        assert response.status_code == 200
        assert seen["timeout"] == health_module.READINESS_TIMEOUT_SECONDS
        assert seen["timeout"] <= 2.0


class TestDependencyEndpoints:
    @pytest.mark.parametrize("healthy", [True, False])
    async def test_database_endpoint_keeps_shape_and_returns_503_when_down(self, client, healthy):
        class Session:
            async def execute(self, *args, **kwargs):
                if healthy:
                    return self

                raise RuntimeError("db down")

            def first(self):
                return None

        app.dependency_overrides[get_session] = lambda: Session()
        try:
            response = await client.get("/api/v1/health/database")
        finally:
            app.dependency_overrides.pop(get_session, None)

        assert response.status_code == (200 if healthy else 503)
        body = response.json()
        assert set(body) == {"status", "database", "timestamp"}
        assert body["status"] == ("healthy" if healthy else "unhealthy")
        assert body["database"] == ("connected" if healthy else "disconnected")
        assert "db down" not in response.text

    @pytest.mark.parametrize("healthy", [True, False])
    async def test_redis_endpoint_keeps_shape_and_returns_503_when_down(
        self, client, monkeypatch, healthy
    ):
        async def probe() -> None:
            if not healthy:
                raise redis_lib.ConnectionError("redis down")

        monkeypatch.setattr(health_module, "verify_redis_available", probe)

        response = await client.get("/api/v1/health/redis")
        assert response.status_code == (200 if healthy else 503)
        body = response.json()
        assert set(body) == {"status", "redis", "timestamp"}
        assert body["status"] == ("healthy" if healthy else "unhealthy")
        assert body["redis"] == ("connected" if healthy else "disconnected")
        assert "redis down" not in response.text

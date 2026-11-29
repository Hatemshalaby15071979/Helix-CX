"""Phase 3F-B: distributed API rate limiting (real Redis + fakeredis)."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
import redis.asyncio as aioredis

from app.core.config import settings
from app.main import app
from app.services import throttling
from app.services import api_rate_limit
from app.services.api_rate_limit import POLICIES, check_rate_limit, policy_for

REAL_REDIS = "redis://127.0.0.1:6380/15"  # disposable local instance; no credentials printed


def _set_policy(monkeypatch, rpm: int):
    monkeypatch.setattr(api_rate_limit, "POLICIES", (("/api/v1", rpm),))


def _restore_real_redis(monkeypatch):
    # conftest autouse replaces this with fakeredis; restore real factory.
    import importlib

    importlib.reload(throttling)
    monkeypatch.setattr(settings, "REDIS_URL", REAL_REDIS)


async def _client(**headers):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver", headers=headers)


def test_policy_table():
    assert policy_for("/api/v1/auth/token") == 60
    assert policy_for("/api/v1/knowledge/search") == 60
    assert policy_for("/api/v1/knowledge/upload") == 120
    assert policy_for("/api/v1/unknown") == 300
    assert all(rpm > 0 for _, rpm in POLICIES)


@pytest.mark.asyncio
async def test_per_ip_limit_returns_429_and_headers(monkeypatch):
    monkeypatch.setattr(settings, "API_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_DEFAULT_RPM", 1)
    _set_policy(monkeypatch, 1)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_WINDOW_SECONDS", 60)
    _restore_real_redis(monkeypatch)
    async with await _client() as c:
        r1 = await c.get("/api/v1/health")
        assert r1.status_code == 200
        assert "x-ratelimit-limit" in r1.headers
        r2 = await c.get("/api/v1/health")
    assert r2.status_code == 429
    assert int(r2.headers["retry-after"]) >= 1
    assert r2.headers["x-ratelimit-remaining"] == "0"
    assert r2.json()["detail"] == "Too many requests"


@pytest.mark.asyncio
async def test_multi_instance_consistency(monkeypatch):
    """Two ASGI clients share one Redis backend (multi-instance behavior)."""
    monkeypatch.setattr(settings, "API_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_DEFAULT_RPM", 2)
    _set_policy(monkeypatch, 2)
    _restore_real_redis(monkeypatch)
    async with await _client() as c1, await _client() as c2:
        assert (await c1.get("/api/v1/health")).status_code == 200
        assert (await c2.get("/api/v1/health")).status_code == 200
        r3 = await c1.get("/api/v1/health")
    assert r3.status_code == 429


@pytest.mark.asyncio
async def test_tenant_and_user_scopes_from_token(monkeypatch):
    from app.core.security import create_access_token

    monkeypatch.setattr(settings, "API_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_DEFAULT_RPM", 1000)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_USER_RPM", 0)
    _restore_real_redis(monkeypatch)
    token = create_access_token(
        user_id="11111111-1111-1111-1111-111111111111",
        tenant_id="22222222-2222-2222-2222-222222222222",
        token_version=1,
        roles=[],
    )
    async with await _client(authorization=f"Bearer {token}") as c:
        r = await c.get("/api/v1/health")
    assert r.status_code == 429  # user scope blocked even with high IP limit


@pytest.mark.asyncio
async def test_untrusted_forwarded_header_ignored(monkeypatch):
    monkeypatch.setattr(settings, "API_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_DEFAULT_RPM", 2)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", [])
    _set_policy(monkeypatch, 2)
    _restore_real_redis(monkeypatch)
    async with await _client(**{"x-forwarded-for": "203.0.113.9"}) as c:
        for _ in range(3):
            r = await c.get("/api/v1/health")
    assert r.status_code == 429  # all charged to the same direct IP


@pytest.mark.asyncio
async def test_login_throttle_not_double_charged(monkeypatch):
    """The general limiter excludes login routes; Phase 3B owns them."""
    monkeypatch.setattr(settings, "API_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_DEFAULT_RPM", 1)
    _set_policy(monkeypatch, 1)
    _restore_real_redis(monkeypatch)

    class _Req:
        class _Url:
            path = "/api/v1/auth/token"

        url = _Url()
        headers: dict = {}

    assert await check_rate_limit(_Req()) is None
    assert await check_rate_limit(_Req()) is None


@pytest.mark.asyncio
async def test_redis_failure_fail_closed_and_generic_error(monkeypatch):
    monkeypatch.setattr(settings, "API_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_FAILURE_POLICY", "fail_closed")

    def broken():
        raise ConnectionError("redis down")

    monkeypatch.setattr(throttling, "_get_redis_client", broken)
    async with await _client() as c:
        r = await c.get("/api/v1/health")
    assert r.status_code == 503
    assert "redis" not in r.text.lower()
    assert r.json()["detail"] == "Rate limiting temporarily unavailable"


@pytest.mark.asyncio
async def test_redis_failure_fail_open(monkeypatch):
    monkeypatch.setattr(settings, "API_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_FAILURE_POLICY", "fail_open")

    def broken():
        raise ConnectionError("redis down")

    monkeypatch.setattr(throttling, "_get_redis_client", broken)
    async with await _client() as c:
        r = await c.get("/api/v1/health")
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_real_redis_counters_exist(monkeypatch):
    monkeypatch.setattr(settings, "API_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "API_RATE_LIMIT_DEFAULT_RPM", 1000)
    _restore_real_redis(monkeypatch)
    async with await _client() as c:
        await c.get("/api/v1/health")
    client = aioredis.from_url(REAL_REDIS, decode_responses=True)
    try:
        keys = await client.keys("ratelimit:v3:*")
        assert keys
    finally:
        await client.flushdb()
        await client.aclose()

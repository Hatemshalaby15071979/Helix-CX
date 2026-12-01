"""General-purpose, Redis-backed API rate limiting (Phase 3F-B).

Independent of the Phase 3B login throttle; login endpoints are excluded by
default so a request is not charged twice. Uses one shared Redis client source
(``app.services.throttling._get_redis_client``) and an atomic Lua script, so
counters and TTL are applied consistently across instances. No process-local
fallback: on Redis failure the configured failure policy decides (fail_closed
or fail_open). Client identity is taken from the trusted-proxy-aware resolver;
untrusted forwarded headers are ignored.
"""

from __future__ import annotations

import hashlib
import logging
import time

from fastapi import Request
from redis.asyncio import Redis

from app.core.config import settings
from app.observability.metrics import record_rate_limit, record_redis_failure
from app.services import throttling

_log = logging.getLogger(__name__)

# Atomic INCR + EXPIRE on first hit. Returns (count, ttl_seconds).
_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""

# rpm = requests/minute. Route class prefixes checked in order.
POLICIES: tuple[tuple[str, int], ...] = (
    ("/api/v1/auth", 60),
    ("/api/v1/knowledge/search", 60),
    ("/api/v1/knowledge", 120),
    ("/api/v1/retrieval", 60),
    ("/api/v1/approvals", 120),
    ("/api/v1", 300),
    ("/", 300),
)
DEFAULT_RPM = 300


class RateLimitError(Exception):
    """Redis/rate-limiter infrastructure error."""


def policy_for(path: str) -> int:
    for prefix, rpm in POLICIES:
        if path.startswith(prefix):
            return rpm
    return settings.API_RATE_LIMIT_DEFAULT_RPM


def _identity(value: str) -> str:
    """Pseudonymise identity before using it in a Redis key."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def _key(scope: str, identity: str, path: str) -> str:
    window = int(time.time()) // settings.API_RATE_LIMIT_WINDOW_SECONDS
    return f"ratelimit:v3:{scope}:{_identity(identity)}:{policy_for(path)}:{window}"


async def _incr(client: Redis, key: str, window: int) -> tuple[int, int]:
    result = await client.eval(_LUA, 1, key, window)
    return int(result[0]), int(result[1])


def _client_identity(request: Request) -> tuple[str, str | None, str | None]:
    """Return (ip, user_id, tenant_id). Only trusted proxies influence IP."""
    ip = throttling.resolve_client_ip(request)
    user_id = tenant_id = None
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        try:
            from app.core.security import TokenType, decode_token

            payload = decode_token(auth.split(" ", 1)[1], expected_type=TokenType.ACCESS)
            user_id = payload.sub
            tenant_id = payload.tenant_id
        except Exception:
            # Invalid token: limiter treats as anonymous; auth layer rejects it.
            user_id = tenant_id = None
    return ip, user_id, tenant_id


async def check_rate_limit(request: Request) -> dict[str, int | bool] | None:
    """Return decision info when limited, else None. Never exposes redis details."""
    path = request.url.path
    # Orchestrator probes report dependency state. They must not be masked by
    # the limiter's own Redis dependency: liveness stays 200 during a Redis
    # outage so an orchestrator does not restart a healthy process (G5).
    if (
        not settings.API_RATE_LIMIT_ENABLED
        or path == "/metrics"
        or path in {"/api/v1/health/live", "/api/v1/health/ready"}
    ):
        return None
    # login has its own independent throttle
    if path.startswith("/api/v1/auth/token") or path.startswith("/login"):
        return None

    ip, user_id, tenant_id = _client_identity(request)
    window = settings.API_RATE_LIMIT_WINDOW_SECONDS
    limit = policy_for(path)
    checks: list[tuple[str, str, int]] = [("ip", ip, limit)]
    if user_id:
        checks.append(("user", user_id, settings.API_RATE_LIMIT_USER_RPM))
    if tenant_id:
        checks.append(("tenant", tenant_id, settings.API_RATE_LIMIT_TENANT_RPM))

    retry_after = 1
    try:
        client = throttling._get_redis_client()  # monkeypatchable single source
        for scope, identity, max_requests in checks:
            count, ttl = await _incr(client, _key(scope, identity, path), window)
            retry_after = max(1, ttl if ttl > 0 else window)
            if count > max_requests:
                record_rate_limit(scope, "limited")
                return {
                    "limited": True,
                    "limit": max_requests,
                    "remaining": 0,
                    "reset": retry_after,
                    "retry_after": retry_after,
                }
        record_rate_limit("all", "allowed")
        return None
    except Exception as exc:  # Redis unavailable
        record_redis_failure("rate_limit")
        record_rate_limit("all", "error")
        _log.error("Rate-limit backend failure: %s", type(exc).__name__)
        if settings.API_RATE_LIMIT_FAILURE_POLICY == "fail_closed":
            raise RateLimitError("rate limiting unavailable") from exc
        return None

"""Redis-backed login throttling with per-IP and per-account counters.

All Redis operations use Lua scripts for atomic check-and-increment with TTL.
Per-account keys use HMAC-SHA256 of the normalized email with a dedicated secret,
never the raw email address.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
from typing import TYPE_CHECKING

import redis.asyncio as redis
from redis.asyncio import Redis

from app.core.config import settings

if TYPE_CHECKING:
    from fastapi import Request

log = logging.getLogger(__name__)

# Lua script for atomic INCR with TTL (only sets TTL on first increment)
# Returns current count after increment
_INCR_WITH_TTL = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local current = redis.call('INCR', key)
if current == 1 then
    redis.call('EXPIRE', key, window)
end
return current
"""

# Lua script for atomic INCR that also returns TTL remaining
_INCR_WITH_TTL_AND_REMAINING = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local current = redis.call('INCR', key)
if current == 1 then
    redis.call('EXPIRE', key, window)
end
local ttl = redis.call('TTL', key)
return {current, ttl}
"""


class ThrottleError(Exception):
    """Raised when a throttle limit is exceeded."""

    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class RedisUnavailableError(Exception):
    """Raised when Redis is unavailable and policy is fail_closed."""


def _get_redis_client() -> Redis:
    """Create a Redis client from settings.REDIS_URL."""
    return redis.from_url(settings.REDIS_URL, encoding="utf-8", decode_responses=True)


async def verify_redis_available(timeout: float = 3.0) -> None:
    """Verify Redis connectivity with a PING.

    Raises redis.RedisError or asyncio.TimeoutError on failure. Kept as a
    standalone, patchable helper so the startup probe and the /health/redis
    endpoint share one source of truth, and tests can monkeypatch it without a
    live server.
    """
    client = _get_redis_client()
    try:
        # redis-py 8.x passes extra command kwargs through to the response
        # callback, so ``ping(timeout=...)`` raises TypeError against a real
        # server. Bound the coroutine instead; this works with real Redis and
        # with the fakeredis test double.
        await asyncio.wait_for(client.ping(), timeout=timeout)
    finally:
        await client.aclose()


def _normalize_email(email: str) -> str:
    """Normalize email for consistent hashing: lowercase, stripped."""
    return email.strip().lower()


def _hmac_account_key(email: str) -> str:
    """Generate a per-account Redis key using HMAC-SHA256 of the normalized email.

    The key format is: throttle:acc:<hmac_hex>
    Never uses raw email in the key.
    """
    secret = settings.THROTTLE_ACCOUNT_KEY_SECRET
    if not secret:
        # Dev/test fallback only: production is structurally unable to reach
        # this line because the config guardrail refuses to start with an
        # empty THROTTLE_ACCOUNT_KEY_SECRET. Never relax that guard.
        secret = os.getenv("THROTTLE_TEST_SECRET", "test-secret-do-not-use-in-production")

    normalized = _normalize_email(email)
    digest = hmac.new(secret.encode(), normalized.encode(), hashlib.sha256).hexdigest()
    return f"throttle:acc:{digest}"


def _ip_key(ip: str) -> str:
    """Generate a per-IP Redis key. Format: throttle:ip:<ip>"""
    return f"throttle:ip:{ip}"


async def check_ip_throttle(
    ip: str,
    *,
    client: Redis | None = None,
) -> None:
    """Check and increment the per-IP throttle counter.

    Raises ThrottleError if the limit is exceeded.
    """
    if not ip:
        return

    key = _ip_key(ip)
    limit = settings.THROTTLE_IP_MAX_ATTEMPTS
    window = settings.THROTTLE_IP_WINDOW_SECONDS

    _client = client or _get_redis_client()
    try:
        current = await _client.eval(_INCR_WITH_TTL, 1, key, limit, window)
        if current > limit:
            ttl = await _client.ttl(key)
            raise ThrottleError(
                "Too many login attempts from this IP; please try again later",
                retry_after=max(ttl, 1),
            )
    except redis.RedisError as exc:
        await _handle_redis_failure("ip throttle check", exc)
    finally:
        if client is None:
            await _client.aclose()


async def check_account_throttle(
    email: str,
    *,
    client: Redis | None = None,
) -> None:
    """Check and increment the per-account throttle counter.

    Raises ThrottleError if the limit is exceeded.
    Uses HMAC of normalized email for the Redis key.
    """
    if not email:
        return

    key = _hmac_account_key(email)
    limit = settings.THROTTLE_ACCOUNT_MAX_ATTEMPTS
    window = settings.THROTTLE_ACCOUNT_WINDOW_SECONDS

    _client = client or _get_redis_client()
    try:
        current = await _client.eval(_INCR_WITH_TTL, 1, key, limit, window)
        if current > limit:
            ttl = await _client.ttl(key)
            raise ThrottleError(
                "Too many login attempts for this account; please try again later",
                retry_after=max(ttl, 1),
            )
    except redis.RedisError as exc:
        await _handle_redis_failure("account throttle check", exc)
    finally:
        if client is None:
            await _client.aclose()


async def check_both_throttles(
    ip: str,
    email: str,
    *,
    client: Redis | None = None,
) -> None:
    """Check both per-IP and per-account throttles atomically (best effort).

    Performs both checks; if either fails, raises ThrottleError.
    Uses a shared client if provided (for test atomicity with fakeredis).
    """
    _client = client or _get_redis_client()
    try:
        await check_ip_throttle(ip, client=_client)
        await check_account_throttle(email, client=_client)
    except ThrottleError:
        raise
    except redis.RedisError as exc:
        await _handle_redis_failure("combined throttle check", exc)
    finally:
        if client is None:
            await _client.aclose()


async def clear_account_throttle(email: str, *, client: Redis | None = None) -> None:
    """Clear the per-account throttle counter on successful login."""
    if not email:
        return
    key = _hmac_account_key(email)
    _client = client or _get_redis_client()
    try:
        await _client.delete(key)
    except redis.RedisError as exc:
        log.warning("Failed to clear account throttle for %s: %s", _hmac_account_key(email), exc)
    finally:
        if client is None:
            await _client.aclose()


async def clear_ip_throttle(ip: str, *, client: Redis | None = None) -> None:
    """Clear the per-IP throttle counter (optional, for admin use)."""
    if not ip:
        return
    key = _ip_key(ip)
    _client = client or _get_redis_client()
    try:
        await _client.delete(key)
    except redis.RedisError as exc:
        log.warning("Failed to clear IP throttle for %s: %s", ip, exc)
    finally:
        if client is None:
            await _client.aclose()


async def _handle_redis_failure(operation: str, exc: redis.RedisError) -> None:
    """Handle Redis failure according to configured policy.

    - fail_closed: raise RedisUnavailableError (deny the login attempt)
    - fail_open: log and allow (do not count the attempt)
    """
    policy = settings.THROTTLE_REDIS_FAILURE_POLICY
    log.error("Redis failure during %s: %s (policy=%s)", operation, exc, policy)

    if policy == "fail_closed":
        raise RedisUnavailableError(
            "Login temporarily unavailable due to security system error; please try again"
        ) from exc
    # fail_open: log and continue without throttle counting
    log.warning("Redis unavailable; allowing request per fail_open policy for %s", operation)


def resolve_client_ip(request: Request) -> str:
    """Resolve the client IP from the request, honoring X-Forwarded-For only for trusted proxies.

    Args:
        request: FastAPI Request object

    Returns:
        The client IP address as a string, or "unknown" if unavailable.
    """
    # Direct client IP (always present in test client via ASGITransport)
    direct_ip = request.client.host if request.client else "unknown"

    trusted = settings.TRUSTED_PROXY_IPS
    if not trusted:
        return direct_ip

    # Check if the direct client is a trusted proxy
    if direct_ip not in trusted:
        return direct_ip

    # Direct client is trusted; check X-Forwarded-For
    xff = request.headers.get("x-forwarded-for")
    if not xff:
        return direct_ip

    # X-Forwarded-For can contain multiple IPs; the leftmost is the original client
    # when added by a trusted proxy chain. Take the first one.
    forwarded_ip = xff.split(",")[0].strip()
    if forwarded_ip:
        return forwarded_ip

    return direct_ip


async def record_login_attempt(
    ip: str,
    email: str,
    *,
    client: Redis | None = None,
) -> tuple[int | None, int | None]:
    """Bump both counters without raising; return the post-increment counts.

    Under fail_closed a Redis outage raises RedisUnavailableError; under
    fail_open it logs and returns (None, None).
    """
    _client = client or _get_redis_client()
    try:
        ip_count: int | None = None
        acc_count: int | None = None
        if ip:
            ip_count = await _client.eval(
                _INCR_WITH_TTL,
                1,
                _ip_key(ip),
                settings.THROTTLE_IP_MAX_ATTEMPTS,
                settings.THROTTLE_IP_WINDOW_SECONDS,
            )
        if email:
            acc_count = await _client.eval(
                _INCR_WITH_TTL,
                1,
                _hmac_account_key(email),
                settings.THROTTLE_ACCOUNT_MAX_ATTEMPTS,
                settings.THROTTLE_ACCOUNT_WINDOW_SECONDS,
            )
        return ip_count, acc_count
    except redis.RedisError as exc:
        await _handle_redis_failure("login attempt recording", exc)
        return None, None
    finally:
        if client is None:
            await _client.aclose()


async def throttle_retry_after(
    ip: str,
    email: str,
    *,
    client: Redis | None = None,
) -> int:
    """Seconds until the counters' windows expire; at least 1."""
    _client = client or _get_redis_client()
    keys = [
        k for k in (_ip_key(ip) if ip else None, _hmac_account_key(email) if email else None) if k
    ]
    try:
        ttls = [await _client.ttl(k) for k in keys]
        ttls = [t for t in ttls if t > 0]
        return max(ttls, default=1)
    finally:
        if client is None:
            await _client.aclose()

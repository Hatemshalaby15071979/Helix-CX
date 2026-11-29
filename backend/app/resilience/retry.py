"""Bounded exponential backoff with jitter for idempotent external calls."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.core.config import settings

_log = logging.getLogger(__name__)
T = TypeVar("T")


async def with_retry(
    fn: Callable[[], Awaitable[T]],
    *,
    idempotent: bool,
    max_attempts: int | None = None,
) -> T:
    """Retry only idempotent operations; non-idempotent calls run exactly once."""
    attempts = max_attempts or settings.CIRCUIT_BREAKER_RETRY_MAX_ATTEMPTS
    if not idempotent:
        return await fn()
    last: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            return await fn()
        except Exception as exc:
            last = exc
            if attempt + 1 >= attempts:
                break
            delay = settings.CIRCUIT_BREAKER_RETRY_BASE_DELAY * (2**attempt)
            delay += random.uniform(0, delay * 0.25)  # full-ish jitter avoids storms
            await asyncio.sleep(delay)
    assert last is not None
    raise last

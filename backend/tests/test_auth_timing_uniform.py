"""R14-B/N20b: deactivated accounts must not be timing-distinguishable.

Before the fix, ``authenticate_user`` raised for inactive users *before*
``verify_password``, so that path skipped one Argon2 verification (~55 ms)
and returned measurably faster than unknown-account / wrong-password.
R14 measured medians of 41.5 ms (inactive) vs 97.3 ms (unknown) at 2
tenants. The fix pays one dummy verification on the inactive path.

Timing assertions are inherently loose: this asserts the inactive median is
at least 70% of the unknown-account median (i.e. the dummy verification is
being paid), over 5 reps each — not an equality bound.
"""

import statistics
import time
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_password_hash
from app.models import User
from app.services.authentication import AuthenticationError, authenticate_user


@pytest.mark.asyncio
async def test_inactive_user_path_pays_verification_cost(db_session: AsyncSession, test_tenant):
    email = f"inactive-{uuid.uuid4().hex[:8]}@example.com"
    db_session.add(
        User(
            tenant_id=test_tenant.id,
            email=email,
            password_hash=get_password_hash("CorrectHorse1!"),
            full_name="Inactive",
            is_active=False,
            is_verified=True,
        )
    )
    await db_session.commit()

    async def timed(email_: str, password: str) -> float:
        started = time.perf_counter()
        try:
            await authenticate_user(db_session, email=email_, password=password, ip="127.0.0.1")
        except AuthenticationError:
            pass
        return (time.perf_counter() - started) * 1000

    unknown_email = f"nobody-{uuid.uuid4().hex[:8]}@example.com"
    # Warm up (hash params, fakeredis, engine) outside the measured reps.
    await timed(email, "CorrectHorse1!")
    await timed(unknown_email, "CorrectHorse1!")

    inactive_times = [await timed(email, "CorrectHorse1!") for _ in range(5)]
    unknown_times = [await timed(unknown_email, "CorrectHorse1!") for _ in range(5)]

    inactive_median = statistics.median(inactive_times)
    unknown_median = statistics.median(unknown_times)
    assert inactive_median >= 0.7 * unknown_median, (
        f"inactive path is still faster than the unknown-account path "
        f"(inactive median {inactive_median:.1f} ms vs unknown "
        f"{unknown_median:.1f} ms; reps inactive={inactive_times} unknown={unknown_times}) "
        f"— the dummy verification is not being paid"
    )

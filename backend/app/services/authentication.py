"""Credential verification shared by the API and the browser session.

There is one implementation of sign-in. The token endpoint and the HTMX login
route both call :func:`authenticate_user`, so lockout, timing equalisation and
tenant disambiguation cannot drift between the two surfaces.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import get_password_hash, needs_rehash, verify_password
from app.core.security_events import (
    ACCOUNT_LOCKOUT,
    AUTH_FAILURE,
    AUTH_SUCCESS,
    RATE_LIMIT_VIOLATION,
    emit_security_event,
)
from app.db.tenant_context import set_tenant_context
from app.models import Tenant, User
from app.services.throttling import (
    ThrottleError,
    _hmac_account_key,
    clear_account_throttle,
    record_login_attempt,
    throttle_retry_after,
)

# A hash of a value no user will supply. Verifying against it when the account
# does not exist keeps the failure path's cost close to the success path, so
# response timing does not reveal which emails are registered.
DUMMY_HASH = get_password_hash("not-a-real-password-for-timing-only")


class AuthenticationError(Exception):
    """Credentials are wrong, the account is inactive, or it does not exist."""


class AccountLockedError(Exception):
    """Too many failed attempts; the account is temporarily locked."""


class TenantSelectionRequiredError(Exception):
    """The email exists in more than one tenant and none was named."""


def as_aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def resolve_tenant(session: AsyncSession, identifier: str) -> Tenant | None:
    """Find a tenant by domain or id. Domains are unique; ids are opaque."""
    identifier = identifier.strip()
    try:
        tenant_id = uuid.UUID(identifier)
    except ValueError:
        tenant_id = None

    clauses = [func.lower(Tenant.domain) == identifier.lower()]
    if tenant_id is not None:
        clauses.append(Tenant.id == tenant_id)

    result = await session.execute(select(Tenant).where(or_(*clauses)))
    return result.scalar_one_or_none()


def _email_pseudonym(email: str) -> str:
    """Non-reversible pseudonym for an email (never log raw email)."""
    return _hmac_account_key(email)


async def _commit_keeping_tenant(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Commit, then restore the RLS tenant context for the next transaction.

    ``set_config(..., is_local=True)`` is transaction-scoped: the context set
    for the SELECT is gone as soon as the transaction commits, and every
    commit below is followed by more tenant-scoped work (the lockout UPDATE,
    the post-commit refresh, the refresh-token INSERT). Without re-applying
    it, RLS hides those rows under the least-privilege runtime role.
    """
    await session.commit()
    await set_tenant_context(session, str(tenant_id))


async def authenticate_user(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    tenant: str | None = None,
    ip: str | None = None,
) -> User:
    """Return the user these credentials name, or raise a typed refusal.

    Every failure path costs one password verification so that response timing
    does not disclose whether an address is registered.
    """
    email = email.strip().lower()

    # Bump the throttle counters first, without raising: the 429 gate is
    # applied only on the failure paths below, so a correct password is
    # never blocked by the counters, and a nonexistent account never 429s.
    ip_count: int | None = None
    acc_count: int | None = None
    if ip or email:
        ip_count, acc_count = await record_login_attempt(ip, email)
    over_limit = (ip_count or 0) > settings.THROTTLE_IP_MAX_ATTEMPTS or (
        acc_count or 0
    ) > settings.THROTTLE_ACCOUNT_MAX_ATTEMPTS

    async def _blocked() -> ThrottleError:
        emit_security_event(
            RATE_LIMIT_VIOLATION,
            ip_address=ip,
            subject=_email_pseudonym(email),
            reason="login_throttle_exceeded",
        )
        return ThrottleError(
            "Too many login attempts; please try again later",
            retry_after=await throttle_retry_after(ip, email),
        )

    stmt = select(User).where(func.lower(User.email) == email)

    if tenant:
        tenant_row = await resolve_tenant(session, tenant)
        if tenant_row is None or not tenant_row.is_active:
            verify_password(password, DUMMY_HASH)
            raise AuthenticationError("incorrect email or password")
        # RLS: the users policy compares tenant_id to app.current_tenant_id(),
        # which is NULL until the verified context is set. Set it before the
        # SELECT or a correct credential returns zero rows under helix_runtime.
        await set_tenant_context(session, str(tenant_row.id))
        stmt = stmt.where(User.tenant_id == tenant_row.id)
        candidates = list((await session.execute(stmt)).scalars())
    else:
        # Email is unique per tenant, not globally, so the same address may
        # exist in several organisations. A global scan of users is impossible
        # under RLS, so walk the active tenants one at a time, each inside its
        # own verified context.
        candidates = []
        tenant_ids = list(
            (await session.execute(select(Tenant.id).where(Tenant.is_active.is_(True)))).scalars()
        )
        for tenant_id in tenant_ids:
            await set_tenant_context(session, str(tenant_id))
            found = list(
                (
                    await session.execute(
                        select(User).where(
                            func.lower(User.email) == email,
                            User.tenant_id == tenant_id,
                        )
                    )
                ).scalars()
            )
            candidates.extend(found)

    if not candidates:
        # Uniform failure: no account enumeration. Clear the account counter
        # so a guessed address cannot starve a real one, but never 429.
        verify_password(password, DUMMY_HASH)
        if ip:
            await clear_account_throttle(email)
        emit_security_event(
            AUTH_FAILURE, ip_address=ip, subject=_email_pseudonym(email), reason="unknown_account"
        )
        raise AuthenticationError("incorrect email or password")

    if len(candidates) > 1:
        raise TenantSelectionRequiredError(
            "this email exists in several tenants; supply the tenant parameter"
        )

    user = candidates[0]
    # The write path below must run under the user's own tenant. The no-tenant
    # branch above ends with the last tenant it probed, which need not be this
    # user's.
    await set_tenant_context(session, str(user.tenant_id))

    now = datetime.now(UTC)
    if user.locked_until is not None and as_aware(user.locked_until) > now:
        if over_limit:
            raise await _blocked()
        emit_security_event(
            ACCOUNT_LOCKOUT, ip_address=ip, subject=_email_pseudonym(email), reason="already_locked"
        )
        raise AccountLockedError("account temporarily locked after repeated failed sign-ins")

    if not user.is_active:
        # R14-B/N20b: pay one verification against the dummy hash before
        # refusing, exactly like the unknown-account path. Without this the
        # inactive branch returned ~55 ms faster (one Argon2 verify skipped),
        # making deactivated accounts timing-distinguishable.
        verify_password(password, DUMMY_HASH)
        raise AuthenticationError("incorrect email or password")

    if not verify_password(password, user.password_hash):
        emit_security_event(
            AUTH_FAILURE,
            ip_address=ip,
            subject=_email_pseudonym(email),
            actor_id=str(user.id),
            tenant_id=str(user.tenant_id),
            reason="bad_password",
        )
        if over_limit:
            raise await _blocked()

        # Use conditional UPDATE for concurrency safety. Only count genuine
        # credential failures (not infra/DB/Redis errors).
        old_locked = user.locked_until
        base = user.failed_login_attempts or 0
        if old_locked is not None and as_aware(old_locked) <= now:
            # Expired lockout: start the counter back at zero.
            await session.execute(
                update(User)
                .where(User.id == user.id)
                .where(User.locked_until == old_locked)
                .values(locked_until=None, failed_login_attempts=0)
            )
            await _commit_keeping_tenant(session, user.tenant_id)
            await session.refresh(user)
            base = user.failed_login_attempts or 0

        new_attempts = base + 1
        if new_attempts >= settings.MAX_FAILED_LOGINS:
            result = await session.execute(
                update(User)
                .where(User.id == user.id)
                .where(User.failed_login_attempts == base)
                .values(
                    failed_login_attempts=0,
                    locked_until=now + timedelta(minutes=settings.LOCKOUT_MINUTES),
                )
            )
            await _commit_keeping_tenant(session, user.tenant_id)
            await session.refresh(user)
            if result.rowcount == 0:
                raise AuthenticationError("incorrect email or password")
            emit_security_event(
                ACCOUNT_LOCKOUT,
                ip_address=ip,
                subject=_email_pseudonym(email),
                actor_id=str(user.id),
                tenant_id=str(user.tenant_id),
                reason="max_failed_logins",
            )
            raise AccountLockedError("account temporarily locked after repeated failed sign-ins")

        result = await session.execute(
            update(User)
            .where(User.id == user.id)
            .where(User.failed_login_attempts == base)
            .values(failed_login_attempts=new_attempts)
        )
        await _commit_keeping_tenant(session, user.tenant_id)
        await session.refresh(user)
        if result.rowcount == 0:
            raise AuthenticationError("incorrect email or password")
        raise AuthenticationError("incorrect email or password")

    # Successful login: reset failure counters and clear the account throttle.
    # The IP counter is left intact on purpose. G8: upgrade a legacy bcrypt or
    # old-parameter hash in the same UPDATE, only on a verified success.
    values: dict[str, object] = {
        "failed_login_attempts": 0,
        "locked_until": None,
        "last_login": now,
    }
    if settings.PASSWORD_REHASH_ON_LOGIN and needs_rehash(user.password_hash):
        values["password_hash"] = get_password_hash(password)
    await session.execute(update(User).where(User.id == user.id).values(**values))
    await _commit_keeping_tenant(session, user.tenant_id)

    if ip:
        await clear_account_throttle(email)

    # Return refreshed user
    await session.refresh(user)
    emit_security_event(
        AUTH_SUCCESS,
        ip_address=ip,
        actor_id=str(user.id),
        tenant_id=str(user.tenant_id),
        subject=_email_pseudonym(email),
    )
    return user

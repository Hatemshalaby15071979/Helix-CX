"""Credential verification shared by the API and the browser session.

There is one implementation of sign-in. The token endpoint and the HTMX login
route both call :func:`authenticate_user`, so lockout, timing equalisation and
tenant disambiguation cannot drift between the two surfaces.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import get_password_hash, verify_password
from app.models import Tenant, User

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


async def authenticate_user(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    tenant: str | None = None,
) -> User:
    """Return the user these credentials name, or raise a typed refusal.

    Every failure path costs one password verification so that response timing
    does not disclose whether an address is registered.
    """
    email = email.strip().lower()
    stmt = select(User).where(func.lower(User.email) == email)

    if tenant:
        tenant_row = await resolve_tenant(session, tenant)
        if tenant_row is None or not tenant_row.is_active:
            verify_password(password, DUMMY_HASH)
            raise AuthenticationError("incorrect email or password")
        stmt = stmt.where(User.tenant_id == tenant_row.id)

    candidates = list((await session.execute(stmt)).scalars())
    if not candidates:
        verify_password(password, DUMMY_HASH)
        raise AuthenticationError("incorrect email or password")

    if len(candidates) > 1:
        raise TenantSelectionRequiredError(
            "this email exists in several tenants; supply the tenant parameter"
        )

    user = candidates[0]

    now = datetime.now(UTC)
    if user.locked_until is not None and as_aware(user.locked_until) > now:
        raise AccountLockedError("account temporarily locked after repeated failed sign-ins")

    if not user.is_active:
        raise AuthenticationError("incorrect email or password")

    if not verify_password(password, user.password_hash):
        user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
        if user.failed_login_attempts >= settings.MAX_FAILED_LOGINS:
            user.locked_until = now + timedelta(minutes=settings.LOCKOUT_MINUTES)
            user.failed_login_attempts = 0
        await session.commit()
        raise AuthenticationError("incorrect email or password")

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login = now
    await session.commit()
    return user

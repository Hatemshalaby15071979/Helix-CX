"""Request-scoped authentication and authorisation dependencies.

The tenant a request acts on is derived from the verified token and the user
row it names. Nothing in the request body or query string can change it; a
mismatching ``tenant_id`` supplied by a client is rejected rather than ignored.
"""

import uuid
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.permissions import Permission, permissions_for
from app.core.security import TokenError, TokenType, decode_token
from app.core.security_events import (
    AUTHORIZATION_FAILURE,
    CROSS_TENANT_ACCESS_ATTEMPT,
    emit_security_event,
)
from app.db import get_session
from app.db.tenant_context import set_tenant_context
from app.models import Tenant, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"{settings.API_V1_STR}/auth/token", auto_error=False)

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)
_FORBIDDEN = HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")


@dataclass(frozen=True)
class Principal:
    """The authenticated caller and the tenant it is allowed to act within."""

    user: User
    tenant_id: uuid.UUID
    roles: tuple[str, ...]

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    @property
    def permissions(self) -> frozenset[Permission]:
        return permissions_for(self.roles)

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions


def _parse_uuid(value: str | None) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise _UNAUTHORIZED from exc


async def get_current_principal(
    token: str | None = Depends(oauth2_scheme),
    session: AsyncSession = Depends(get_session),
) -> Principal:
    """Resolve the caller from a bearer token, or raise 401."""
    if not token:
        raise _UNAUTHORIZED

    try:
        payload = decode_token(token, expected_type=TokenType.ACCESS)
    except TokenError as exc:
        raise _UNAUTHORIZED from exc

    user_id = _parse_uuid(payload.sub)
    tenant_id = _parse_uuid(payload.tenant_id)

    # The token is signature-verified, and the row is still checked against the
    # tenant it names below. Inject the tenant into the transaction before the
    # SELECT: ``users`` is RLS-protected and ``app.current_tenant_id()`` is NULL
    # until the context is set, so under the least-privilege runtime role the
    # row would otherwise be invisible and every request would 401. The third
    # argument to set_config is True (local-only), so the value never survives
    # a pooled connection; get_session() also clears it on the way out.
    await set_tenant_context(session, str(tenant_id))

    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        raise _UNAUTHORIZED
    if not user.is_active:
        raise _UNAUTHORIZED

    # A token minted before a password change or forced logout carries an old
    # version and must stop working immediately.
    if payload.token_version != user.token_version:
        raise _UNAUTHORIZED

    # The token names a tenant; the row must agree. This catches a token that
    # outlived a user being moved between tenants.
    if user.tenant_id != tenant_id:
        raise _UNAUTHORIZED

    tenant = (
        await session.execute(select(Tenant).where(Tenant.id == tenant_id))
    ).scalar_one_or_none()
    if tenant is None or not tenant.is_active:
        raise _FORBIDDEN

    return Principal(user=user, tenant_id=tenant_id, roles=tuple(user.active_role_names))


async def get_current_user(
    principal: Principal = Depends(get_current_principal),
) -> User:
    """The authenticated user row."""
    return principal.user


async def get_current_tenant_id(
    principal: Principal = Depends(get_current_principal),
) -> uuid.UUID:
    """The tenant the caller may act within."""
    return principal.tenant_id


def require(*permissions: Permission):
    """Dependency factory: the caller must hold every listed permission."""

    async def _dependency(
        principal: Principal = Depends(get_current_principal),
    ) -> Principal:
        granted = principal.permissions
        missing = [p for p in permissions if p not in granted]
        if missing:
            emit_security_event(
                AUTHORIZATION_FAILURE,
                actor_id=str(principal.user_id),
                tenant_id=str(principal.tenant_id),
                missing=sorted(missing),
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Missing permission: " + ", ".join(sorted(missing)),
            )
        return principal

    return _dependency


def require_any(*permissions: Permission):
    """Dependency factory: the caller must hold at least one permission."""

    async def _dependency(
        principal: Principal = Depends(get_current_principal),
    ) -> Principal:
        if not principal.permissions.intersection(permissions):
            emit_security_event(
                AUTHORIZATION_FAILURE,
                actor_id=str(principal.user_id),
                tenant_id=str(principal.tenant_id),
                reason="no_matching_permission",
            )
            raise _FORBIDDEN
        return principal

    return _dependency


def ensure_tenant(principal: Principal, requested: uuid.UUID | str | None) -> None:
    """Reject a request that names a tenant other than the caller's own.

    Routes that never accept a tenant parameter call this with ``None`` and it
    is a no-op. Routes that still expose one for backward compatibility get a
    403 instead of a silently ignored parameter.
    """
    if requested is None:
        return
    try:
        requested_id = uuid.UUID(str(requested))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid tenant id"
        ) from exc
    if requested_id != principal.tenant_id:
        emit_security_event(
            CROSS_TENANT_ACCESS_ATTEMPT,
            actor_id=str(principal.user_id),
            tenant_id=str(principal.tenant_id),
            requested_tenant=str(requested_id),
        )
        raise _FORBIDDEN

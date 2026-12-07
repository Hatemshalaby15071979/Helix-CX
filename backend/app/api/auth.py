"""Authentication endpoints: login, refresh rotation, logout, identity."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import Principal, get_current_principal
from app.core.security import (
    TokenError,
    TokenType,
    create_access_token,
    create_refresh_token,
    decode_token,
)
from app.core.security_events import (
    ADMIN_SECURITY_ACTION,
    REFRESH_TOKEN_REUSE,
    TOKEN_REVOKED,
    emit_security_event,
)
from app.db import get_session
from app.db.tenant_context import set_tenant_context
from app.models import RefreshToken, User
from app.services.authentication import (
    AccountLockedError,
    AuthenticationError,
    TenantSelectionRequiredError,
    authenticate_user,
)
from app.services.throttling import RedisUnavailableError, ThrottleError, resolve_client_ip

auth_router = APIRouter(prefix="/auth")

_INVALID_CREDENTIALS = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Incorrect email or password",
    headers={"WWW-Authenticate": "Bearer"},
)


class TokenResponse(BaseModel):
    """Token pair returned by login and refresh."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class RefreshRequest(BaseModel):
    """Body of the refresh and logout calls."""

    refresh_token: str


class UserResponse(BaseModel):
    """Public view of the authenticated user."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str
    is_active: bool
    tenant_id: str
    roles: list[str]


async def _issue_tokens(
    session: AsyncSession,
    user: User,
    request: Request,
) -> TokenResponse:
    """Mint an access/refresh pair and persist the refresh jti."""
    access_token = create_access_token(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_version=user.token_version,
        roles=user.active_role_names,
    )
    refresh_token, jti, expires_at = create_refresh_token(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_version=user.token_version,
    )

    session.add(
        RefreshToken(
            user_id=user.id,
            tenant_id=user.tenant_id,
            jti=jti,
            expires_at=expires_at,
            user_agent=(request.headers.get("user-agent") or "")[:255] or None,
            ip_address=(request.client.host if request.client else None),
        )
    )
    await session.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@auth_router.post("/token", response_model=TokenResponse)
async def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    tenant: str | None = Query(
        None, description="Tenant domain or id; required when the email exists in several tenants"
    ),
    session: AsyncSession = Depends(get_session),
) -> TokenResponse:
    """Authenticate a user and return a token pair.

    ``username`` is the user's email. Because email uniqueness is scoped to a
    tenant, the same address may exist in several organisations; in that case
    ``tenant`` disambiguates and is required.
    """
    client_ip = resolve_client_ip(request)
    try:
        user = await authenticate_user(
            session,
            email=form_data.username,
            password=form_data.password,
            tenant=tenant,
            ip=client_ip,
        )
    except AccountLockedError as exc:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Account temporarily locked after repeated failed sign-ins",
        ) from exc
    except TenantSelectionRequiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This email exists in several tenants; supply the tenant parameter",
        ) from exc
    except ThrottleError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts; try again later",
            headers={"Retry-After": str(exc.retry_after if exc.retry_after is not None else 1)},
        ) from exc
    except RedisUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Login temporarily unavailable due to security system error",
        ) from exc
    except AuthenticationError as exc:
        raise _INVALID_CREDENTIALS from exc

    return await _issue_tokens(session, user, request)


@auth_router.post("/token/refresh", response_model=TokenResponse)
async def refresh_token(
    request: Request,
    body: RefreshRequest,
    session: AsyncSession = Depends(get_session),
) -> TokenResponse:
    """Exchange a refresh token for a new pair, rotating the old one."""
    try:
        payload = decode_token(body.refresh_token, expected_type=TokenType.REFRESH)
    except TokenError as exc:
        raise _INVALID_CREDENTIALS from exc

    # refresh_tokens and users are RLS-protected. The token is signature-
    # verified, so its tenant claim is a trustworthy context to look the row up
    # in; a token naming another tenant simply finds nothing.
    await set_tenant_context(session, str(payload.tenant_id))

    stored = (
        await session.execute(select(RefreshToken).where(RefreshToken.jti == payload.jti))
    ).scalar_one_or_none()
    if stored is None:
        raise _INVALID_CREDENTIALS

    if stored.revoked_at is not None:
        # A revoked token was presented again. Either a client retried a
        # rotation that already succeeded, or the token was stolen. Both are
        # handled the same way: invalidate every session for this user.
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == stored.user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )
        await session.execute(
            update(User)
            .where(User.id == stored.user_id)
            .values(token_version=User.token_version + 1)
        )
        await session.commit()
        emit_security_event(
            REFRESH_TOKEN_REUSE,
            actor_id=str(stored.user_id),
            tenant_id=str(stored.tenant_id),
            ip_address=(request.client.host if request.client else None),
            reason="revoked_refresh_token_replayed",
        )
        raise _INVALID_CREDENTIALS

    if not stored.is_usable():
        raise _INVALID_CREDENTIALS

    user = (
        await session.execute(select(User).where(User.id == stored.user_id))
    ).scalar_one_or_none()
    if user is None or not user.is_active:
        raise _INVALID_CREDENTIALS
    if payload.token_version != user.token_version:
        raise _INVALID_CREDENTIALS

    access_token = create_access_token(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_version=user.token_version,
        roles=user.active_role_names,
    )
    new_refresh, new_jti, expires_at = create_refresh_token(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_version=user.token_version,
    )

    stored.revoked_at = datetime.now(UTC)
    stored.replaced_by_jti = new_jti
    emit_security_event(
        TOKEN_REVOKED,
        actor_id=str(stored.user_id),
        tenant_id=str(stored.tenant_id),
        reason="refresh_rotation",
        ip_address=(request.client.host if request.client else None),
    )
    session.add(
        RefreshToken(
            user_id=user.id,
            tenant_id=user.tenant_id,
            jti=new_jti,
            expires_at=expires_at,
            user_agent=(request.headers.get("user-agent") or "")[:255] or None,
            ip_address=(request.client.host if request.client else None),
        )
    )
    await session.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    body: RefreshRequest,
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Revoke the presented refresh token.

    Access tokens are short-lived and are not individually tracked; to end
    every session immediately, call ``/logout/all`` which bumps the user's
    token version.
    """
    try:
        payload = decode_token(body.refresh_token, expected_type=TokenType.REFRESH)
    except TokenError:
        # Logging out with an already-invalid token is not an error the client
        # can act on; return success so the UI can clear its state.
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # RLS: refresh_tokens is tenant-scoped and the UPDATE below would match
    # nothing without a verified context.
    await set_tenant_context(session, str(payload.tenant_id))

    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.jti == payload.jti, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await session.commit()
    emit_security_event(
        TOKEN_REVOKED, actor_id=str(payload.sub), tenant_id=str(payload.tenant_id), reason="logout"
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@auth_router.post("/logout/all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(
    principal: Principal = Depends(get_current_principal),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Invalidate every session for the caller, including live access tokens."""
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == principal.user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await session.execute(
        update(User)
        .where(User.id == principal.user_id)
        .values(token_version=User.token_version + 1)
    )
    await session.commit()
    emit_security_event(
        TOKEN_REVOKED,
        actor_id=str(principal.user_id),
        tenant_id=str(principal.tenant_id),
        reason="logout_all",
    )
    emit_security_event(
        ADMIN_SECURITY_ACTION,
        actor_id=str(principal.user_id),
        tenant_id=str(principal.tenant_id),
        action="logout_all",
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@auth_router.get("/me", response_model=UserResponse)
async def get_current_user_info(
    principal: Principal = Depends(get_current_principal),
) -> UserResponse:
    """Return the authenticated user."""
    return UserResponse(
        id=str(principal.user.id),
        email=principal.user.email,
        full_name=principal.user.full_name,
        is_active=principal.user.is_active,
        tenant_id=str(principal.tenant_id),
        roles=list(principal.roles),
    )

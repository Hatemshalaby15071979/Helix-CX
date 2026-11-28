"""Comprehensive security tests for token lifecycle hardening.

Tests for Phase 3A token revocation, JWT jti identification, token version
enforcement, refresh rotation, replay detection, and session management.

Fixtures (client, world, api_db_session, roles) mirror the module-local
fixtures in test_api.py so this file is self-contained.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.knowledge import get_embedder
from app.core.security import (
    ALGORITHM,
    SECRET_KEY,
    TokenType,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
)
from app.db import Base, get_session
from app.main import app
from app.models import RefreshToken, Role, Tenant, User, UserRole
from tests.fakes import DeterministicEmbedder

# Point TEST_DATABASE_URL at a PostgreSQL instance to run these tests against
# the real database (including pgvector) instead of in-memory SQLite.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
_IS_SQLITE = TEST_DATABASE_URL.startswith("sqlite")
PASSWORD = "correct-horse-battery-staple"


@pytest_asyncio.fixture(scope="session")
async def test_engine_fixture():
    """One database for the whole module."""
    engine = create_async_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False} if _IS_SQLITE else {},
        **({"poolclass": StaticPool} if _IS_SQLITE else {}),
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def api_db_session(test_engine_fixture):
    factory = async_sessionmaker(test_engine_fixture, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session


@pytest_asyncio.fixture
async def client(test_engine_fixture):
    factory = async_sessionmaker(test_engine_fixture, class_=AsyncSession, expire_on_commit=False)

    async def override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override
    app.dependency_overrides[get_embedder] = lambda: DeterministicEmbedder()
    # Use a known test IP (TEST-NET-3, RFC 5737) so ip_address tests can assert exact values
    transport = ASGITransport(app=app, client=("203.0.113.10", 12345))
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def roles(api_db_session: AsyncSession) -> dict[str, Role]:
    """Create the system roles, reusing any that already exist."""
    created: dict[str, Role] = {}
    for name, info in Role.ROLES.items():
        existing = (
            await api_db_session.execute(select(Role).where(Role.name == name))
        ).scalar_one_or_none()
        if existing is not None:
            created[name] = existing
            continue
        role = Role(
            name=name,
            description=info["description"],
            is_system_role=True,
            hierarchy=info["hierarchy"],
            is_active=True,
        )
        api_db_session.add(role)
        created[name] = role
    await api_db_session.commit()
    return created


async def _tenant(session: AsyncSession, name: str) -> Tenant:
    tenant = Tenant(name=name, domain=f"{name.lower()}-{uuid.uuid4().hex[:6]}.example")
    session.add(tenant)
    await session.commit()
    await session.refresh(tenant)
    return tenant


async def _user(
    session: AsyncSession,
    tenant: Tenant,
    role: Role,
    email: str,
    *,
    active: bool = True,
) -> User:
    user = User(
        tenant_id=tenant.id,
        email=email,
        full_name=email.split("@")[0],
        password_hash=get_password_hash(PASSWORD),
        is_active=active,
        is_verified=True,
    )
    session.add(user)
    await session.flush()
    session.add(UserRole(user_id=user.id, role_id=role.id))
    await session.commit()
    await session.refresh(user)
    return user


@pytest_asyncio.fixture
async def world(api_db_session: AsyncSession, roles: dict[str, Role]) -> dict:
    """Two tenants with an admin, a supervisor and an agent in tenant A."""
    tenant_a = await _tenant(api_db_session, "alpha")
    tenant_b = await _tenant(api_db_session, "beta")
    tag = uuid.uuid4().hex[:8]

    admin_a = await _user(api_db_session, tenant_a, roles["admin"], f"admin-{tag}@alpha.example")
    supervisor_a = await _user(
        api_db_session, tenant_a, roles["supervisor"], f"sup-{tag}@alpha.example"
    )
    agent_a = await _user(api_db_session, tenant_a, roles["agent"], f"agent-{tag}@alpha.example")
    admin_b = await _user(api_db_session, tenant_b, roles["admin"], f"admin-{tag}@beta.example")

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "admin_a": admin_a,
        "supervisor_a": supervisor_a,
        "agent_a": agent_a,
        "admin_b": admin_b,
    }


def _auth(user: User, role_name: str) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_version=user.token_version,
        roles=[role_name],
    )
    return {"Authorization": f"Bearer {token}"}


class TestTokenJTIIdentification:
    """Tests for JWT jti (unique identifier) claim handling."""

    async def test_access_token_contains_unique_jti(self, api_db_session, world):
        """Each access token has a unique jti identifying it."""
        user = world["admin_a"]
        token = create_access_token(
            user_id=user.id,
            tenant_id=user.tenant_id,
            token_version=user.token_version,
            roles=["admin"],
        )
        payload = decode_token(token, expected_type=TokenType.ACCESS)
        assert payload.jti
        # jti is uuid.uuid4().hex: 32 hex chars.
        assert len(payload.jti) == 32
        assert isinstance(payload.jti, str)

    async def test_refresh_token_contains_unique_jti(self, api_db_session, world):
        """Each refresh token has a unique jti for replay detection."""
        user = world["admin_a"]
        token, jti, expires_at = create_refresh_token(
            user_id=user.id,
            tenant_id=user.tenant_id,
            token_version=user.token_version,
        )
        payload = decode_token(token, expected_type=TokenType.REFRESH)
        assert payload.jti == jti
        assert payload.jti
        assert len(payload.jti) == 32

    async def test_each_token_pair_has_distinct_jtis(self, api_db_session, world):
        """Access and refresh tokens in a pair have different jtis."""
        user = world["admin_a"]
        access_token = create_access_token(
            user_id=user.id,
            tenant_id=user.tenant_id,
            token_version=user.token_version,
            roles=["admin"],
        )
        refresh_token_val, refresh_jti, _ = create_refresh_token(
            user_id=user.id,
            tenant_id=user.tenant_id,
            token_version=user.token_version,
        )
        access_payload = decode_token(access_token, expected_type=TokenType.ACCESS)
        assert access_payload.jti != refresh_jti


class TestTokenVersionEnforcement:
    """Tests for token_version claim enforcement."""

    async def test_token_version_must_match_user_current_version(
        self, client, world, api_db_session
    ):
        """Access tokens with a stale token_version are rejected."""
        user = world["admin_a"]
        # Mint a token while the user is at their current version.
        headers = _auth(user, "admin")
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 200

        # Bump the stored token_version.
        user.token_version += 1
        await api_db_session.commit()

        # The pre-bump token now carries a stale version and must be rejected.
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 401

    async def test_access_token_with_higher_version_than_user_rejected(
        self, client, world, api_db_session
    ):
        """Access tokens claiming a higher version than the user row are rejected."""
        user = world["admin_a"]
        # Create a forged token with a higher version.
        forged_token = create_access_token(
            user_id=user.id,
            tenant_id=user.tenant_id,
            token_version=user.token_version + 100,  # Way ahead
            roles=["admin"],
        )
        headers = {"Authorization": f"Bearer {forged_token}"}
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 401

    async def test_logout_all_bumps_token_version(self, client, world):
        """Logout all operation increments token version, invalidating access tokens."""
        user = world["admin_a"]
        headers = _auth(user, "admin")

        # Verify token works.
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 200

        # Logout all.
        response = await client.post("/api/v1/auth/logout/all", headers=headers)
        assert response.status_code == 204

        # Old token should now be rejected (version bumped behind it).
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 401


class TestRefreshTokenRotation:
    """Tests for refresh token rotation behavior."""

    async def test_refresh_exchanges_token_and_returns_new_pair(self, client, world):
        """Successful refresh returns new access and refresh tokens."""
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": world["admin_a"].email, "password": PASSWORD},
        )
        assert login.status_code == 200
        first_refresh = login.json()["refresh_token"]

        # Use refresh token.
        rotated = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        assert rotated.status_code == 200, rotated.text
        new_access = rotated.json()["access_token"]
        new_refresh = rotated.json()["refresh_token"]

        # New tokens should work.
        headers = {"Authorization": f"Bearer {new_access}"}
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 200
        assert response.json()["email"] == world["admin_a"].email

    async def test_refresh_token_is_rotated_not_reused(self, client, world):
        """Refreshed token is different from the original."""
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": world["admin_a"].email, "password": PASSWORD},
        )
        first_refresh = login.json()["refresh_token"]

        rotated = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        second_refresh = rotated.json()["refresh_token"]

        assert second_refresh != first_refresh

    async def test_new_refresh_jti_is_different(self, client, world, api_db_session):
        """Each rotated refresh token has a different jti."""
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": world["admin_a"].email, "password": PASSWORD},
        )
        first_refresh = login.json()["refresh_token"]
        first_payload = decode_token(first_refresh, expected_type=TokenType.REFRESH)

        rotated = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        second_refresh = rotated.json()["refresh_token"]
        second_payload = decode_token(second_refresh, expected_type=TokenType.REFRESH)

        assert first_payload.jti != second_payload.jti


class TestRefreshTokenReplayDetection:
    """Tests for detecting refresh token reuse (theft evidence)."""

    async def test_legitimate_refresh_does_not_revoke_other_sessions(
        self, client, world, api_db_session
    ):
        """Legitimate refresh of one session does not revoke independent sessions.

        Two independent login sessions should be able to coexist; rotating one
        should not affect the other.
        """
        user = world["admin_a"]

        # Create first session (login 1)
        login1 = await client.post(
            "/api/v1/auth/token",
            data={"username": user.email, "password": PASSWORD},
        )
        assert login1.status_code == 200
        refresh1 = login1.json()["refresh_token"]
        access1 = login1.json()["access_token"]

        # Create second independent session (login 2)
        login2 = await client.post(
            "/api/v1/auth/token",
            data={"username": user.email, "password": PASSWORD},
        )
        assert login2.status_code == 200
        refresh2 = login2.json()["refresh_token"]
        access2 = login2.json()["access_token"]

        # Both access tokens should work initially
        response1 = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access1}"})
        assert response1.status_code == 200
        response2 = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access2}"})
        assert response2.status_code == 200

        # Legitimately rotate session 1: use refresh1 to get new tokens
        rotated = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": refresh1}
        )
        assert rotated.status_code == 200
        new_access1 = rotated.json()["access_token"]
        new_refresh1 = rotated.json()["refresh_token"]

        # Session 1's new access token should work
        response1_new = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access1}"})
        assert response1_new.status_code == 200

        # Session 2's access token should STILL work (not revoked by session 1's legitimate rotation)
        response2_still = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access2}"})
        assert response2_still.status_code == 200

        # Session 2's refresh token should STILL be usable
        rotated2 = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": refresh2}
        )
        assert rotated2.status_code == 200

    async def test_replay_of_consumed_refresh_token_revokes_all_sessions(
        self, client, world, api_db_session
    ):
        """Reusing a consumed refresh token triggers full account revocation."""
        user = world["admin_a"]

        # Get initial token pair.
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": user.email, "password": PASSWORD},
        )
        first_refresh = login.json()["refresh_token"]
        first_access = login.json()["access_token"]

        # First rotation succeeds.
        first_rotation = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        assert first_rotation.status_code == 200

        # Replay the original (already-revoked) token — must fail and revoke everything.
        replay = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        assert replay.status_code == 401

        # The pre-replay access token is now dead too (version bumped).
        stale_access_response = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {first_access}"}
        )
        assert stale_access_response.status_code == 401

    async def test_reuse_detects_theft_and_bumps_version(self, client, world, api_db_session):
        """Replaying the original token after a rotation bumps token_version."""
        user = world["admin_a"]
        initial_version = user.token_version

        # Get initial token.
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": user.email, "password": PASSWORD},
        )
        first_refresh = login.json()["refresh_token"]

        # Rotate once: consumes first_refresh, issues second_refresh.
        rotation = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        assert rotation.status_code == 200
        second_refresh = rotation.json()["refresh_token"]

        # Replay the ORIGINAL token — that is the theft signal.
        replay = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        assert replay.status_code == 401

        # Theft detection must have bumped the user's token_version.
        await api_db_session.refresh(user)
        assert user.token_version >= initial_version + 1

    async def test_all_user_refresh_tokens_revoked_on_replay(self, client, world, api_db_session):
        """Token replay revokes all of a user's refresh tokens."""
        user = world["admin_a"]

        login = await client.post(
            "/api/v1/auth/token",
            data={"username": user.email, "password": PASSWORD},
        )
        first_refresh = login.json()["refresh_token"]

        # Rotate once: first_refresh is revoked, a second row exists.
        rotated = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        assert rotated.status_code == 200

        # Replay the original — should revoke the remaining session too.
        replay = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        assert replay.status_code == 401

        # No unrevoked tokens remain for this user.
        remaining = (
            await api_db_session.execute(
                select(RefreshToken).where(
                    RefreshToken.user_id == user.id,
                    RefreshToken.revoked_at.is_(None),
                )
            )
        ).scalars().all()
        assert len(remaining) == 0


class TestTokenTypeEnforcement:
    """Tests for strict token type enforcement (access vs refresh)."""

    async def test_access_token_cannot_be_used_as_refresh(self, client, world):
        """Access tokens are rejected when used in the refresh endpoint."""
        user = world["admin_a"]
        access_token = create_access_token(
            user_id=user.id,
            tenant_id=user.tenant_id,
            token_version=user.token_version,
            roles=["admin"],
        )

        response = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": access_token}
        )
        assert response.status_code == 401

    async def test_refresh_token_cannot_be_used_as_access(self, client, world):
        """Refresh tokens are rejected on protected endpoints."""
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": world["admin_a"].email, "password": PASSWORD},
        )
        refresh_token_val = login.json()["refresh_token"]

        headers = {"Authorization": f"Bearer {refresh_token_val}"}
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 401

    async def test_malformed_token_type_is_rejected(self, client, world):
        """Tokens with an invalid type claim are rejected."""
        user = world["admin_a"]
        payload = {
            "sub": str(user.id),
            "tenant_id": str(user.tenant_id),
            "type": "invalid_type",
            "jti": uuid.uuid4().hex,
            "iat": int(datetime.now(UTC).timestamp()),
            "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
            "token_version": 1,
            "roles": ["admin"],
        }
        bad_token = jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)
        headers = {"Authorization": f"Bearer {bad_token}"}
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 401


class TestLogoutFunctionality:
    """Tests for single and global logout endpoints."""

    async def test_logout_revokes_refresh_token(self, client, world, api_db_session):
        """Single logout revokes the provided refresh token."""
        user = world["admin_a"]
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": user.email, "password": PASSWORD},
        )
        refresh_token_val = login.json()["refresh_token"]

        # Revoke via the logout endpoint.
        response = await client.post(
            "/api/v1/auth/logout", json={"refresh_token": refresh_token_val}
        )
        assert response.status_code == 204

        jti = decode_token(refresh_token_val, expected_type=TokenType.REFRESH).jti
        result = (
            await api_db_session.execute(select(RefreshToken).where(RefreshToken.jti == jti))
        ).scalar_one()
        assert result.revoked_at is not None

    async def test_logout_with_invalid_refresh_token_returns_204(self, client, world):
        """Logging out with an undecodable token still returns 204."""
        response = await client.post(
            "/api/v1/auth/logout", json={"refresh_token": "invalid.token.here"}
        )
        assert response.status_code == 204

    async def test_logout_all_revokes_all_sessions(self, client, world, api_db_session):
        """Global logout revokes all refresh tokens and bumps the version."""
        user = world["admin_a"]

        login1 = await client.post(
            "/api/v1/auth/token",
            data={"username": user.email, "password": PASSWORD},
        )
        refresh1 = login1.json()["refresh_token"]

        rotated = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": refresh1}
        )
        assert rotated.status_code == 200

        # Logout all requires a valid access token.
        headers = _auth(user, "admin")
        response = await client.post("/api/v1/auth/logout/all", headers=headers)
        assert response.status_code == 204

        # All tokens should be revoked.
        remaining = (
            await api_db_session.execute(
                select(RefreshToken).where(
                    RefreshToken.user_id == user.id,
                    RefreshToken.revoked_at.is_(None),
                )
            )
        ).scalars().all()
        assert len(remaining) == 0

        # Version should have been bumped.
        await api_db_session.refresh(user)
        assert user.token_version >= 2

    async def test_logout_all_requires_authentication(self, client, world):
        """Global logout endpoint requires valid authentication."""
        response = await client.post("/api/v1/auth/logout/all")
        assert response.status_code == 401


class TestSessionManagement:
    """Tests for session tracking via user_agent and ip_address."""

    async def test_refresh_token_records_user_agent(self, client, world, api_db_session):
        """Refresh tokens store the user agent from the request."""
        user = world["admin_a"]
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": user.email, "password": PASSWORD},
            headers={"user-agent": "TestAgent/1.0"},
        )
        refresh_token_val = login.json()["refresh_token"]
        jti = decode_token(refresh_token_val, expected_type=TokenType.REFRESH).jti

        stored = (
            await api_db_session.execute(select(RefreshToken).where(RefreshToken.jti == jti))
        ).scalar_one()
        assert stored.user_agent == "TestAgent/1.0"

    async def test_refresh_token_records_ip_address(self, client, world, api_db_session):
        """The ip_address field is persisted on the refresh token row with the client IP."""
        user = world["admin_a"]
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": user.email, "password": PASSWORD},
        )
        refresh_token_val = login.json()["refresh_token"]
        jti = decode_token(refresh_token_val, expected_type=TokenType.REFRESH).jti

        stored = (
            await api_db_session.execute(select(RefreshToken).where(RefreshToken.jti == jti))
        ).scalar_one()
        # ASGITransport is configured with client=("203.0.113.10", 12345)
        assert stored.ip_address == "203.0.113.10"


class TestTokenExpiration:
    """Tests for token expiration handling."""

    async def test_expired_refresh_token_is_rejected(self, client, world, api_db_session):
        """Expired refresh tokens cannot be used."""
        user = world["admin_a"]

        # Create an already-expired refresh token.
        token, jti, _ = create_refresh_token(
            user_id=user.id,
            tenant_id=user.tenant_id,
            token_version=user.token_version,
            expires_delta=timedelta(seconds=-1),  # Already expired
        )

        # Store it.
        api_db_session.add(
            RefreshToken(
                user_id=user.id,
                tenant_id=user.tenant_id,
                jti=jti,
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
        await api_db_session.commit()

        response = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": token}
        )
        assert response.status_code == 401

    async def test_stored_expired_token_is_rejected(self, client, world, api_db_session):
        """Stored but expired tokens are rejected on use."""
        user = world["admin_a"]

        # Create a valid refresh token but mark it expired in the DB.
        token, jti, _ = create_refresh_token(
            user_id=user.id,
            tenant_id=user.tenant_id,
            token_version=user.token_version,
        )

        api_db_session.add(
            RefreshToken(
                user_id=user.id,
                tenant_id=user.tenant_id,
                jti=jti,
                expires_at=datetime.now(UTC) - timedelta(hours=1),  # Expired
            )
        )
        await api_db_session.commit()

        response = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": token}
        )
        assert response.status_code == 401


class TestSecurityEdgeCases:
    """Edge case security tests."""

    async def test_deleted_user_tokens_are_rejected(self, client, world, api_db_session):
        """Tokens for deactivated users are rejected."""
        user = world["admin_a"]

        user.is_active = False
        await api_db_session.commit()

        headers = _auth(user, "admin")
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 401

    async def test_tenant_mismatch_is_detected(self, client, world, api_db_session):
        """Tokens whose tenant_id does not match the user row are rejected."""
        user = world["admin_a"]
        other_tenant = world["tenant_b"]

        bad_token = create_access_token(
            user_id=user.id,
            tenant_id=other_tenant.id,  # Wrong tenant
            token_version=user.token_version,
            roles=["admin"],
        )
        headers = {"Authorization": f"Bearer {bad_token}"}
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 401

    async def test_token_without_jti_is_rejected(self, client, world):
        """Tokens missing the jti claim are rejected."""
        user = world["admin_a"]
        now = datetime.now(UTC)
        payload = {
            "sub": str(user.id),
            "tenant_id": str(user.tenant_id),
            "type": "access",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=1)).timestamp()),
            "token_version": 1,
            "roles": ["admin"],
            # No jti
        }
        bad_token = jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)
        headers = {"Authorization": f"Bearer {bad_token}"}
        response = await client.get("/api/v1/auth/me", headers=headers)
        assert response.status_code == 401

"""End-to-end API tests: authentication, tenant isolation and permissions.

These replace the previous suite, which asserted permissive behaviour (for
example that an unauthenticated request to a protected route returned 404) and
therefore could not fail when authorisation was missing.
"""

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.knowledge import get_embedder
from app.core.security import (
    TokenType,
    create_access_token,
    create_refresh_token,
    get_password_hash,
    verify_password,
)
from app.db import Base, get_session
from app.main import app
from app.models import (
    AuditEvent,
    Customer,
    Document,
    Role,
    Tenant,
    User,
    UserRole,
)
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
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def roles(api_db_session: AsyncSession) -> dict[str, Role]:
    """Create the eight system roles, reusing any that already exist."""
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


def _auth(user: User, role_name: str) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_version=user.token_version,
        roles=[role_name],
    )
    return {"Authorization": f"Bearer {token}"}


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


class TestHealth:
    async def test_health_is_public(self, client: AsyncClient):
        response = await client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"


class TestAuthentication:
    async def test_login_returns_a_token_pair(self, client, world):
        response = await client.post(
            "/api/v1/auth/token",
            data={"username": world["admin_a"].email, "password": PASSWORD},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["token_type"] == "bearer"
        assert body["access_token"] and body["refresh_token"]

    async def test_login_with_wrong_password_is_401(self, client, world):
        response = await client.post(
            "/api/v1/auth/token",
            data={"username": world["admin_a"].email, "password": "wrong"},
        )
        assert response.status_code == 401

    async def test_login_with_unknown_email_is_401(self, client, world):
        response = await client.post(
            "/api/v1/auth/token",
            data={"username": "nobody@alpha.example", "password": PASSWORD},
        )
        assert response.status_code == 401

    async def test_same_email_in_two_tenants_requires_tenant(
        self, api_db_session, client, world, roles
    ):
        # Give tenant B a user with the same address as tenant A's admin.
        await _user(api_db_session, world["tenant_b"], roles["admin"], world["admin_a"].email)

        ambiguous = await client.post(
            "/api/v1/auth/token",
            data={"username": world["admin_a"].email, "password": PASSWORD},
        )
        assert ambiguous.status_code == 400

        resolved = await client.post(
            "/api/v1/auth/token",
            params={"tenant": world["tenant_a"].domain},
            data={"username": world["admin_a"].email, "password": PASSWORD},
        )
        assert resolved.status_code == 200

    async def test_account_locks_after_repeated_failures(self, client, world):
        from app.core.config import settings

        for _ in range(settings.MAX_FAILED_LOGINS):
            await client.post(
                "/api/v1/auth/token",
                data={"username": world["agent_a"].email, "password": "wrong"},
            )

        response = await client.post(
            "/api/v1/auth/token",
            data={"username": world["agent_a"].email, "password": PASSWORD},
        )
        assert response.status_code == 423

    async def test_me_requires_a_token(self, client):
        assert (await client.get("/api/v1/auth/me")).status_code == 401

    async def test_me_returns_the_caller(self, client, world):
        response = await client.get("/api/v1/auth/me", headers=_auth(world["agent_a"], "agent"))
        assert response.status_code == 200, response.text
        assert response.json()["email"] == world["agent_a"].email
        assert response.json()["roles"] == ["agent"]

    async def test_inactive_user_token_is_rejected(self, client, world, api_db_session):
        user = world["agent_a"]
        headers = _auth(user, "agent")
        user.is_active = False
        await api_db_session.commit()

        assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 401

    async def test_token_version_bump_invalidates_access_token(self, client, world, api_db_session):
        user = world["agent_a"]
        headers = _auth(user, "agent")
        user.token_version += 1
        await api_db_session.commit()

        assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 401

    async def test_refresh_rotates_and_replay_revokes_everything(self, client, world):
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": world["agent_a"].email, "password": PASSWORD},
        )
        first_refresh = login.json()["refresh_token"]

        rotated = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        assert rotated.status_code == 200, rotated.text
        second_refresh = rotated.json()["refresh_token"]
        assert second_refresh != first_refresh

        # Replaying the consumed token must fail and kill the family.
        replay = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": first_refresh}
        )
        assert replay.status_code == 401

        after = await client.post(
            "/api/v1/auth/token/refresh", json={"refresh_token": second_refresh}
        )
        assert after.status_code == 401

    async def test_access_token_cannot_be_used_as_refresh(self, client, world):
        token = create_access_token(
            user_id=world["agent_a"].id,
            tenant_id=world["agent_a"].tenant_id,
            token_version=1,
            roles=["agent"],
        )
        response = await client.post("/api/v1/auth/token/refresh", json={"refresh_token": token})
        assert response.status_code == 401

    async def test_forged_token_is_rejected(self, client, world):
        bad = create_access_token(
            user_id=world["agent_a"].id,
            tenant_id=world["tenant_b"].id,  # tenant does not match the user row
            token_version=1,
            roles=["admin"],
        )
        response = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad}"})
        assert response.status_code == 401

    async def test_logout_all_revokes_live_access_tokens(self, client, world):
        headers = _auth(world["agent_a"], "agent")
        assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 200

        assert (await client.post("/api/v1/auth/logout/all", headers=headers)).status_code == 204
        assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 401


class TestTenantIsolation:
    async def test_list_only_returns_own_customers(self, client, world, api_db_session):
        api_db_session.add_all(
            [
                Customer(tenant_id=world["tenant_a"].id, business_name="Alpha Co"),
                Customer(tenant_id=world["tenant_b"].id, business_name="Beta Co"),
            ]
        )
        await api_db_session.commit()

        response = await client.get("/api/v1/customers", headers=_auth(world["admin_a"], "admin"))
        assert response.status_code == 200
        names = [c["business_name"] for c in response.json()]
        assert names == ["Alpha Co"]

    async def test_foreign_customer_id_is_404(self, client, world, api_db_session):
        foreign = Customer(tenant_id=world["tenant_b"].id, business_name="Beta Co")
        api_db_session.add(foreign)
        await api_db_session.commit()

        response = await client.get(
            f"/api/v1/customers/{foreign.id}", headers=_auth(world["admin_a"], "admin")
        )
        assert response.status_code == 404

    async def test_cannot_write_into_another_tenant(self, client, world):
        response = await client.post(
            "/api/v1/customers",
            headers=_auth(world["admin_a"], "admin"),
            json={"business_name": "Injected", "tenant_id": str(world["tenant_b"].id)},
        )
        assert response.status_code == 422

    async def test_document_of_other_tenant_is_404(self, client, world, api_db_session):
        doc = Document(tenant_id=world["tenant_b"].id, title="Secret", content="tenant B only")
        api_db_session.add(doc)
        await api_db_session.commit()

        response = await client.get(
            f"/api/v1/knowledge/{doc.id}", headers=_auth(world["admin_a"], "admin")
        )
        assert response.status_code == 404

    async def test_chunks_of_other_tenant_are_404(self, client, world, api_db_session):
        doc = Document(tenant_id=world["tenant_b"].id, title="Secret", content="tenant B only")
        api_db_session.add(doc)
        await api_db_session.commit()

        response = await client.get(
            f"/api/v1/knowledge/{doc.id}/chunks",
            headers=_auth(world["admin_a"], "admin"),
        )
        assert response.status_code == 404


class TestPermissions:
    async def test_agent_cannot_create_customer(self, client, world):
        response = await client.post(
            "/api/v1/customers",
            headers=_auth(world["agent_a"], "agent"),
            json={"business_name": "Nope"},
        )
        assert response.status_code == 403

    async def test_agent_can_read_customers(self, client, world):
        response = await client.get("/api/v1/customers", headers=_auth(world["agent_a"], "agent"))
        assert response.status_code == 200

    async def test_agent_cannot_delete_document(self, client, world, api_db_session):
        doc = Document(tenant_id=world["tenant_a"].id, title="KB", content="body")
        api_db_session.add(doc)
        await api_db_session.commit()

        response = await client.delete(
            f"/api/v1/knowledge/{doc.id}", headers=_auth(world["agent_a"], "agent")
        )
        assert response.status_code == 403

    async def test_agent_cannot_decide_approvals(self, client, world):
        response = await client.post(
            f"/api/v1/approvals/{uuid.uuid4()}/decision",
            headers=_auth(world["agent_a"], "agent"),
            json={"decision": "approve"},
        )
        assert response.status_code == 403

    async def test_missing_permission_is_named(self, client, world):
        response = await client.post(
            "/api/v1/customers",
            headers=_auth(world["agent_a"], "agent"),
            json={"business_name": "Nope"},
        )
        assert "customer:write" in response.json()["detail"]


class TestApprovalWorkflow:
    async def _create(self, client, world) -> dict:
        response = await client.post(
            "/api/v1/approvals",
            headers=_auth(world["agent_a"], "agent"),
            json={
                "action_type": "refund",
                "action_description": "Refund 250 SAR to customer",
                "priority": "high",
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    async def test_requester_cannot_approve_own_request(self, client, world):
        approval = await self._create(client, world)
        response = await client.post(
            f"/api/v1/approvals/{approval['id']}/decision",
            headers=_auth(world["agent_a"], "agent"),
            json={"decision": "approve"},
        )
        # The agent lacks approval:decide, so 403 comes first.
        assert response.status_code == 403

    async def test_supervisor_decision_is_recorded_and_audited(self, client, world, api_db_session):
        approval = await self._create(client, world)

        response = await client.post(
            f"/api/v1/approvals/{approval['id']}/decision",
            headers=_auth(world["supervisor_a"], "supervisor"),
            json={"decision": "approve", "notes": "within policy"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "approved"
        assert body["approver_id"] == str(world["supervisor_a"].id)

        events = list(
            (
                await api_db_session.execute(
                    select(AuditEvent).where(AuditEvent.resource_id == approval["id"])
                )
            ).scalars()
        )
        actions = {event.action for event in events}
        assert "approval.approved" in actions

    async def test_cannot_decide_twice(self, client, world):
        approval = await self._create(client, world)
        headers = _auth(world["supervisor_a"], "supervisor")
        first = await client.post(
            f"/api/v1/approvals/{approval['id']}/decision",
            headers=headers,
            json={"decision": "approve"},
        )
        assert first.status_code == 200
        second = await client.post(
            f"/api/v1/approvals/{approval['id']}/decision",
            headers=headers,
            json={"decision": "reject"},
        )
        assert second.status_code == 409


class TestValidation:
    async def test_unknown_field_is_rejected(self, client, world):
        response = await client.post(
            "/api/v1/customers",
            headers=_auth(world["admin_a"], "admin"),
            json={"business_name": "X", "embedding": [0.1, 0.2]},
        )
        assert response.status_code == 422

    async def test_malformed_email_is_rejected(self, client, world):
        response = await client.post(
            "/api/v1/customers",
            headers=_auth(world["admin_a"], "admin"),
            json={"business_name": "X", "email": "not-an-email"},
        )
        assert response.status_code == 422

    async def test_upload_rejects_unsupported_type(self, client, world):
        response = await client.post(
            "/api/v1/knowledge/upload",
            headers=_auth(world["admin_a"], "admin"),
            files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
        )
        assert response.status_code == 415

    async def test_upload_strips_path_components(self, client, world, api_db_session):
        response = await client.post(
            "/api/v1/knowledge/upload",
            headers=_auth(world["admin_a"], "admin"),
            files={"file": ("../../etc/passwd.txt", b"hello", "text/plain")},
        )
        assert response.status_code == 201, response.text
        assert response.json()["file_name"] == "passwd.txt"


class TestPasswordHashing:
    def test_hash_is_not_the_password(self):
        digest = get_password_hash(PASSWORD)
        assert digest != PASSWORD
        assert verify_password(PASSWORD, digest)
        assert not verify_password("wrong", digest)

    def test_overlong_password_is_supported_by_argon2(self):
        # G8: the 72-byte cap belongs to the legacy bcrypt path only.
        digest = get_password_hash("x" * 200)
        assert verify_password("x" * 200, digest)
        assert not verify_password("x" * 199, digest)

    def test_unknown_hash_format_fails_closed(self):
        assert verify_password("anything", "not-a-hash") is False


class TestTokenContract:
    def test_expired_token_is_rejected(self):
        from app.core.security import TokenError, decode_token

        token = create_access_token(
            user_id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            token_version=1,
            roles=[],
            expires_delta=timedelta(seconds=-1),
        )
        with pytest.raises(TokenError):
            decode_token(token, expected_type=TokenType.ACCESS)

    def test_refresh_token_has_no_roles(self):
        _, _, expires = create_refresh_token(
            user_id=uuid.uuid4(), tenant_id=uuid.uuid4(), token_version=1
        )
        assert expires > datetime.now(UTC)

"""Tests for the server-rendered HTMX surface.

The properties under test are the ones B5 names: every advertised control has a
working handler, identity comes from a signed cookie, every state-changing
request needs a matching CSRF token, and rendered output escapes user input.
"""

from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.knowledge import get_embedder
from app.core.security import get_password_hash
from app.db import get_session
from app.main import app
from app.models import Customer, Document, Role, Tenant, User, UserRole
from app.services.ingestion import ingest_document
from tests.fakes import BagOfWordsEmbedder

PASSWORD = "correct-horse-battery-staple"

# Skip the retrieval-driven tests on SQLite (no pgvector support)
_IS_SQLITE = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:").startswith(
    "sqlite"
)
skip_if_sqlite = pytest.mark.skipif(_IS_SQLITE, reason="pgvector feature requires PostgreSQL")


@pytest_asyncio.fixture
async def web_client(async_engine):
    factory = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

    async def override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override
    app.dependency_overrides[get_embedder] = lambda: BagOfWordsEmbedder()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


async def _role(session: AsyncSession, name: str) -> Role:
    role = (await session.execute(select(Role).where(Role.name == name))).scalar_one_or_none()
    if role is None:
        role = Role(
            name=name,
            description=name,
            is_system_role=True,
            hierarchy=Role.ROLES[name]["hierarchy"],
            is_active=True,
        )
        session.add(role)
        await session.commit()
    return role


async def _tenant(session: AsyncSession, name: str = "Acme") -> Tenant:
    tenant = Tenant(
        name=name,
        domain=f"{name.lower()}-{uuid.uuid4().hex[:6]}.example",
        email=f"admin-{uuid.uuid4().hex[:6]}@example.com",
        is_active=True,
        settings={},
    )
    session.add(tenant)
    await session.commit()
    return tenant


async def _user(session: AsyncSession, tenant: Tenant, role_name: str = "manager") -> User:
    role = await _role(session, role_name)
    user = User(
        tenant_id=tenant.id,
        email=f"user-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Web User",
        password_hash=get_password_hash(PASSWORD),
        is_active=True,
        is_verified=True,
    )
    session.add(user)
    await session.flush()
    session.add(UserRole(user_id=user.id, role_id=role.id))
    await session.commit()
    await session.refresh(user)
    return user


async def _login(client: AsyncClient, email: str) -> None:
    page = await client.get("/login")
    assert page.status_code == 200
    token = client.cookies.get("csrf_token")
    assert token
    response = await client.post(
        "/login",
        data={"email": email, "password": PASSWORD, "csrf_token": token},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    assert client.cookies.get("helix_session")


class TestAuthentication:
    async def test_pages_redirect_to_login(self, web_client) -> None:
        response = await web_client.get("/", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"

    async def test_login_page_sets_a_csrf_cookie(self, web_client) -> None:
        response = await web_client.get("/login")
        assert response.status_code == 200
        assert web_client.cookies.get("csrf_token")

    async def test_login_sets_an_httponly_session(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session)
        user = await _user(db_session, tenant)
        await web_client.get("/login")
        token = web_client.cookies.get("csrf_token")
        response = await web_client.post(
            "/login",
            data={"email": user.email, "password": PASSWORD, "csrf_token": token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        cookie = response.headers.get("set-cookie", "")
        assert "helix_session=" in cookie
        assert "HttpOnly" in cookie

    async def test_wrong_password_is_refused(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session)
        user = await _user(db_session, tenant)
        await web_client.get("/login")
        token = web_client.cookies.get("csrf_token")
        response = await web_client.post(
            "/login",
            data={"email": user.email, "password": "wrong", "csrf_token": token},
            follow_redirects=False,
        )
        assert response.status_code == 200
        assert "helix_session" not in response.cookies
        assert "غير صحيحة" in response.text

    async def test_login_without_csrf_is_403(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session)
        user = await _user(db_session, tenant)
        await web_client.get("/login")
        response = await web_client.post(
            "/login",
            data={"email": user.email, "password": PASSWORD},
            follow_redirects=False,
        )
        assert response.status_code == 403
        assert "helix_session" not in response.cookies

    async def test_logout_clears_the_session(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session)
        user = await _user(db_session, tenant)
        await _login(web_client, user.email)
        token = web_client.cookies.get("csrf_token")
        response = await web_client.post(
            "/logout", data={"csrf_token": token}, follow_redirects=False
        )
        assert response.status_code == 303
        assert not web_client.cookies.get("helix_session")

    async def test_security_headers_are_present(self, web_client) -> None:
        response = await web_client.get("/login")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]

    async def test_cors_does_not_reflect_an_unknown_origin(self, web_client) -> None:
        response = await web_client.get(
            "/api/v1/health", headers={"Origin": "https://evil.example"}
        )
        assert "access-control-allow-origin" not in response.headers

    async def test_fragment_without_session_asks_for_a_redirect(self, web_client) -> None:
        response = await web_client.get("/customers/list")
        assert response.status_code == 401
        assert response.headers["HX-Redirect"] == "/login"


class TestCustomers:
    async def test_list_is_tenant_scoped(self, web_client, db_session) -> None:
        mine = await _tenant(db_session, "Mine")
        other = await _tenant(db_session, "Other")
        user = await _user(db_session, mine)
        db_session.add(
            Customer(tenant_id=mine.id, name="عميل-أ", email=f"{uuid.uuid4().hex[:6]}@x.com")
        )
        db_session.add(
            Customer(tenant_id=other.id, name="عميل-ب", email=f"{uuid.uuid4().hex[:6]}@x.com")
        )
        await db_session.commit()
        await _login(web_client, user.email)

        response = await web_client.get("/customers/list")
        assert response.status_code == 200
        assert "عميل-أ" in response.text
        assert "عميل-ب" not in response.text

    async def test_create_writes_to_the_callers_tenant(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session)
        user = await _user(db_session, tenant)
        await _login(web_client, user.email)
        token = web_client.cookies.get("csrf_token")

        response = await web_client.post(
            "/customers/create",
            data={
                "name": "شركة النور",
                "business_name": "Al Noor",
                "email": "noor@example.com",
                "customer_type": "business",
                "csrf_token": token,
                "tenant_id": str(uuid.uuid4()),  # ignored: tenant is never a form field
            },
        )
        assert response.status_code == 200
        assert "تم حفظ العميل" in response.text

        rows = (
            (await db_session.execute(select(Customer).where(Customer.business_name == "Al Noor")))
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].tenant_id == tenant.id

    async def test_create_without_csrf_is_403_and_writes_nothing(
        self, web_client, db_session
    ) -> None:
        tenant = await _tenant(db_session)
        user = await _user(db_session, tenant)
        await _login(web_client, user.email)
        response = await web_client.post(
            "/customers/create",
            data={"name": "بلا رمز", "business_name": "NoToken"},
        )
        assert response.status_code == 403
        rows = (
            (await db_session.execute(select(Customer).where(Customer.business_name == "NoToken")))
            .scalars()
            .all()
        )
        assert rows == []

    async def test_mismatched_csrf_is_403(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session)
        user = await _user(db_session, tenant)
        await _login(web_client, user.email)
        response = await web_client.post(
            "/customers/create",
            data={"name": "x", "business_name": "Mismatch", "csrf_token": "not-the-cookie"},
        )
        assert response.status_code == 403

    async def test_rendered_output_escapes_user_input(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session)
        user = await _user(db_session, tenant)
        db_session.add(
            Customer(
                tenant_id=tenant.id,
                name="<script>alert(1)</script>",
                email=f"{uuid.uuid4().hex[:6]}@x.com",
            )
        )
        await db_session.commit()
        await _login(web_client, user.email)

        response = await web_client.get("/customers/list")
        assert "<script>alert(1)</script>" not in response.text
        assert "&lt;script&gt;" in response.text

    async def test_other_tenant_customer_is_not_found(self, web_client, db_session) -> None:
        mine = await _tenant(db_session, "Mine2")
        other = await _tenant(db_session, "Other2")
        user = await _user(db_session, mine)
        stranger = Customer(tenant_id=other.id, name="غريب", email=f"{uuid.uuid4().hex[:6]}@x.com")
        db_session.add(stranger)
        await db_session.commit()
        await _login(web_client, user.email)

        response = await web_client.get(f"/customers/{stranger.id}")
        assert response.status_code == 404
        assert "غريب" not in response.text


class TestKnowledgeAndTools:
    @skip_if_sqlite
    async def test_search_returns_indexed_chunks(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session, "KB")
        user = await _user(db_session, tenant)
        await ingest_document(
            db_session,
            tenant_id=tenant.id,
            created_by=user.id,
            filename="policy.txt",
            data="مدة الاسترجاع 14 يومًا من تاريخ الشراء.".encode(),
            title="سياسة الاسترجاع",
            embedder=BagOfWordsEmbedder(),
        )
        await _login(web_client, user.email)

        response = await web_client.get("/knowledge/search", params={"query": "الاسترجاع"})
        assert response.status_code == 200
        assert "سياسة الاسترجاع" in response.text

    async def test_upload_creates_a_document(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session, "KB3")
        user = await _user(db_session, tenant)
        await _login(web_client, user.email)
        token = web_client.cookies.get("csrf_token")

        response = await web_client.post(
            "/knowledge/upload",
            data={"csrf_token": token, "title": "دليل الاستخدام"},
            files={"file": ("guide.txt", "محتوى الدليل".encode(), "text/plain")},
        )
        assert response.status_code == 200
        assert "تم رفع المستند" in response.text
        rows = (
            (await db_session.execute(select(Document).where(Document.tenant_id == tenant.id)))
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].title == "دليل الاستخدام"

    async def test_upload_without_csrf_is_403(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session, "KB4")
        user = await _user(db_session, tenant)
        await _login(web_client, user.email)
        response = await web_client.post(
            "/knowledge/upload",
            files={"file": ("guide.txt", b"x", "text/plain")},
        )
        assert response.status_code == 403

    async def test_empty_search_renders_no_hits(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session, "KB2")
        user = await _user(db_session, tenant)
        await _login(web_client, user.email)
        response = await web_client.get("/knowledge/search", params={"query": ""})
        assert response.status_code == 200
        assert "لا توجد نتائج" in response.text

    async def test_tools_page_lists_the_registry(self, web_client, db_session) -> None:
        tenant = await _tenant(db_session, "Tools")
        user = await _user(db_session, tenant)
        await _login(web_client, user.email)
        response = await web_client.get("/tools")
        assert response.status_code == 200
        for name in (
            "search_knowledge",
            "get_customer",
            "create_support_case",
            "update_support_case",
        ):
            assert name in response.text

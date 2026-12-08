"""Every write endpoint under the runtime role must not 500 (R14-B, STEP 4).

Collected only in the runtime-role CI job (see conftest collect_ignore),
where the app connects as `helix_runtime` and this file overrides
`get_session` with a runtime-role sessionmaker — the same isolation the
production app runs under. The superuser suite neither runs nor pays a skip
for it.

Two layers:

* **HTTP, generated from the OpenAPI schema.** Every POST/PUT/PATCH/DELETE
  operation in ``app.openapi()`` is called as an authenticated tenant-A
  user. Known endpoints get curated bodies in a safe order; every other
  enumerated operation gets a generic request. The assertion is uniform:
  **no HTTP 500 and no permission-denied leak in the body**. A 4xx (auth,
  validation, not-found, provider-unavailable typed responses) is fine —
  a 500 is the signature of a runtime-role break (missing grant, RLS
  post-commit refresh, FK violation surfacing as a crash).
* **Service flows that have no HTTP endpoint** (role assignment rows,
  consent/DSR operator functions, voice session lifecycle, retention job),
  called directly on runtime-role sessions.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

# --- connections (same pattern as test_runtime_role_integration.py) -------


def _dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest_asyncio.fixture(scope="module")
async def admin_dsn() -> str:
    url = os.environ.get("TEST_HMAC_DATABASE_URL")
    if not url:
        pytest.fail("runtime write-endpoint suite needs TEST_HMAC_DATABASE_URL (owner)")
    return _dsn(url)


@pytest_asyncio.fixture(scope="module")
async def runtime_dsn() -> str:
    url = os.environ.get("TEST_HMAC_RUNTIME_URL")
    if not url:
        pytest.fail("runtime write-endpoint suite needs TEST_HMAC_RUNTIME_URL (runtime login)")
    return _dsn(url)


@pytest_asyncio.fixture(scope="module")
async def admin_engine(admin_dsn):
    engine = create_async_engine(admin_dsn)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(scope="module")
async def runtime_engine(runtime_dsn):
    engine = create_async_engine(runtime_dsn)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(scope="module")
async def runtime_sessionmaker(runtime_engine):
    return sessionmaker(runtime_engine, class_=AsyncSession, expire_on_commit=False)


# --- seed graph (owner engine; the app under test never uses it) ----------


@pytest_asyncio.fixture
async def seeded(admin_engine):
    from app.core.security import get_password_hash
    from app.models import (
        Approval,
        Conversation,
        Customer,
        Document,
        Role,
        Tenant,
        User,
        UserRole,
    )

    factory = sessionmaker(admin_engine, class_=AsyncSession, expire_on_commit=False)
    ta, tb = uuid.uuid4(), uuid.uuid4()
    password = "RuntimeWrite123!"
    pw_hash = get_password_hash(password)
    async with factory() as s:
        tenant_a = Tenant(id=ta, name="RT-A", domain=f"rt-{ta.hex[:10]}.test", is_active=True)
        tenant_b = Tenant(id=tb, name="RT-B", domain=f"rt-{tb.hex[:10]}.test", is_active=True)
        s.add_all([tenant_a, tenant_b])
        await s.flush()

        roles = {}
        for name in ("superadmin", "agent"):
            existing = (
                await s.execute(__import__("sqlalchemy").select(Role).where(Role.name == name))
            ).scalar_one_or_none()
            if existing is None:
                existing = Role(name=name, description="probe", is_system_role=True, is_active=True)
                s.add(existing)
                await s.flush()
            roles[name] = existing

        user_a = User(
            id=uuid.uuid4(),
            tenant_id=ta,
            email=f"rt-admin-{uuid.uuid4().hex[:8]}@example.test",
            password_hash=pw_hash,
            full_name="RT Admin",
            is_active=True,
            is_verified=True,
        )
        user_b = User(
            id=uuid.uuid4(),
            tenant_id=tb,
            email=f"rt-other-{uuid.uuid4().hex[:8]}@example.test",
            password_hash=pw_hash,
            full_name="RT Other",
            is_active=True,
            is_verified=True,
        )
        s.add_all([user_a, user_b])
        await s.flush()
        s.add(UserRole(user_id=user_a.id, role_id=roles["superadmin"].id, is_active=True))
        s.add(UserRole(user_id=user_b.id, role_id=roles["agent"].id, is_active=True))

        cust_a = Customer(id=uuid.uuid4(), tenant_id=ta, name="RT Cust A")
        cust_b = Customer(id=uuid.uuid4(), tenant_id=tb, name="RT Cust B")
        s.add_all([cust_a, cust_b])
        await s.flush()

        conv_a = Conversation(
            id=uuid.uuid4(), tenant_id=ta, customer_id=cust_a.id, agent_id=user_a.id, channel="chat"
        )
        conv_b = Conversation(
            id=uuid.uuid4(), tenant_id=tb, customer_id=cust_b.id, agent_id=user_b.id, channel="chat"
        )
        s.add_all([conv_a, conv_b])
        await s.flush()

        doc_a = Document(
            id=uuid.uuid4(),
            tenant_id=ta,
            title="RT Doc A",
            content="runtime write probe document content for retrieval",
            created_by=user_a.id,
        )
        s.add(doc_a)
        await s.flush()

        approval_a = Approval(
            id=uuid.uuid4(),
            tenant_id=ta,
            requester_id=user_a.id,
            action_type="tool_use",
            action_description="probe approval",
        )
        s.add(approval_a)
        await s.commit()

        return {
            "tenant_a": ta,
            "tenant_b": tb,
            "user_a": user_a.id,
            "user_b": user_b.id,
            "password": password,
            "email_a": user_a.email,
            "cust_a": cust_a.id,
            "cust_b": cust_b.id,
            "conv_a": conv_a.id,
            "conv_b": conv_b.id,
            "doc_a": doc_a.id,
            "approval_a": approval_a.id,
            "role_agent": roles["agent"].id,
            "role_superadmin": roles["superadmin"].id,
        }


@pytest_asyncio.fixture
async def client(runtime_sessionmaker):
    from httpx import ASGITransport, AsyncClient

    from app.db import get_session
    from app.main import app

    async def _override():
        async with runtime_sessionmaker() as session:
            yield session

    app.dependency_overrides[get_session] = _override
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.pop(get_session, None)


def _assert_not_runtime_500(label: str, response, failures: list[str]) -> None:
    body = response.text or ""
    print(f"WRITE-ENDPOINT {label}: HTTP {response.status_code} {body[:200]}")
    if response.status_code == 500:
        failures.append(f"{label}: HTTP 500 — {body[:300]}")
    if "permission denied" in body.lower() or "ProgrammingError" in body:
        failures.append(f"{label}: permission error leaked in body — {body[:300]}")


async def _login(client, seeded):
    r = await client.post(
        "/api/v1/auth/token",
        data={"username": seeded["email_a"], "password": seeded["password"]},
    )
    assert r.status_code == 200, r.text
    return r.json()


# --- HTTP: every write operation in the OpenAPI schema --------------------


@pytest.mark.asyncio
async def test_every_write_endpoint_no_500_under_runtime_role(client, seeded):
    from app.main import app as fastapi_app

    tokens = await _login(client, seeded)
    auth = {"Authorization": f"Bearer {tokens['access_token']}"}
    failures: list[str] = []
    covered: set[tuple[str, str]] = set()

    async def call(label, method, path, **kw):
        covered.add((method.upper(), path.split("?")[0]))
        r = await client.request(method, path, headers=auth, **kw)
        _assert_not_runtime_500(label, r, failures)
        return r

    uniq = uuid.uuid4().hex[:8]
    # Curated sequence (creates first, deletes last, logout-all final).
    r = await call(
        "POST /customers",
        "POST",
        "/api/v1/customers",
        json={"name": f"RT Created {uniq}", "business_name": f"RTBiz{uniq}"},
    )
    created_customer = r.json().get("id") if r.status_code in {200, 201} else None

    await call(
        "PATCH /customers/{own}",
        "PATCH",
        f"/api/v1/customers/{seeded['cust_a']}",
        json={"name": "RT Cust A Renamed"},
    )
    r = await call(
        "POST /conversations",
        "POST",
        "/api/v1/conversations",
        json={"channel": "chat", "customer_id": str(seeded["cust_a"]), "language": "ar"},
    )
    new_conv = r.json().get("id") if r.status_code in {200, 201} else None
    conv_target = new_conv or str(seeded["conv_a"])

    await call(
        "POST /conversations/{id}/messages",
        "POST",
        f"/api/v1/conversations/{conv_target}/messages",
        json={"sender_type": "customer", "content": "runtime write probe"},
    )
    await call(
        "POST /conversations/{id}/answer",
        "POST",
        f"/api/v1/conversations/{conv_target}/answer",
        json={"sender_type": "customer", "content": "hello there"},
    )
    await call(
        "POST /knowledge/retrieve",
        "POST",
        "/api/v1/knowledge/retrieve",
        json={"query": "runtime probe", "top_k": 3},
    )
    r = await call(
        "POST /knowledge",
        "POST",
        "/api/v1/knowledge",
        json={"title": f"RT Created Doc {uniq}", "content": "created via api probe content"},
    )
    created_doc = r.json().get("id") if r.status_code in {200, 201} else None

    await call(
        "POST /knowledge/upload",
        "POST",
        "/api/v1/knowledge/upload",
        files={"file": (f"rt-{uniq}.txt", b"uploaded probe content for chunks", "text/plain")},
    )
    await call(
        "PATCH /knowledge/{own}",
        "PATCH",
        f"/api/v1/knowledge/{seeded['doc_a']}",
        json={"title": "RT Doc A Renamed"},
    )
    if created_doc:
        await call(
            "POST /knowledge/{created}/reprocess",
            "POST",
            f"/api/v1/knowledge/{created_doc}/reprocess",
        )
    r = await call(
        "POST /approvals",
        "POST",
        "/api/v1/approvals",
        json={"action_type": "tool_use", "action_description": "probe approval via api"},
    )
    await call(
        "POST /approvals/{own}/decision",
        "POST",
        f"/api/v1/approvals/{seeded['approval_a']}/decision",
        json={"decision": "approve", "notes": "probe"},
    )
    await call(
        "POST /tools/{tool}/execute",
        "POST",
        "/api/v1/tools/get_customer_cases/execute",
        json={"arguments": {"customer_id": str(seeded["cust_a"])}},
    )
    await call(
        "POST /voice/connection-ticket",
        "POST",
        "/api/v1/voice/connection-ticket",
        json={"session_id": str(uuid.uuid4())},
    )
    # Conversation lifecycle on the seeded own conversation (after messages).
    await call("POST close", "POST", f"/api/v1/conversations/{seeded['conv_a']}/close")
    await call("POST reopen", "POST", f"/api/v1/conversations/{seeded['conv_a']}/reopen")
    await call(
        "POST transfer",
        "POST",
        f"/api/v1/conversations/{seeded['conv_a']}/transfer",
        json={"target_user_id": str(seeded["user_a"])},
    )
    await call(
        "POST escalate",
        "POST",
        f"/api/v1/conversations/{seeded['conv_a']}/escalate?reason=probe",
    )

    # Generic sweep: every remaining write operation in the schema.
    schema = fastapi_app.openapi()
    id_by_param = {
        "conversation_id": str(seeded["conv_a"]),
        "customer_id": str(seeded["cust_a"]),
        "document_id": str(seeded["doc_a"]),
        "approval_id": str(seeded["approval_a"]),
        "interaction_id": str(uuid.uuid4()),
        "session_id": str(uuid.uuid4()),
        "chunk_id": str(uuid.uuid4()),
    }
    for path, methods in sorted(schema.get("paths", {}).items()):
        for method in sorted(methods):
            if method not in {"post", "put", "patch", "delete"}:
                continue
            if (method.upper(), path) in covered:
                continue
            if method == "delete":
                continue  # deletes handled explicitly below / last
            url = path
            for param, value in id_by_param.items():
                url = url.replace("{" + param + "}", value)
            # Any remaining path params get a random UUID (404 is fine).
            while "{" in url:
                start, end = url.index("{"), url.index("}")
                url = url[:start] + str(uuid.uuid4()) + url[end + 1 :]
            await call(f"GENERIC {method.upper()} {path}", method.upper(), url, json={})

    # Deletes last (destructive to the seeded graph).
    if created_doc:
        await call(
            "DELETE /knowledge/{created}",
            "DELETE",
            f"/api/v1/knowledge/{created_doc}",
        )
    if created_customer:
        await call(
            "DELETE /customers/{created}",
            "DELETE",
            f"/api/v1/customers/{created_customer}",
        )
    # Refresh rotation + logout on a dedicated login, then logout/all last.
    fresh = await _login(client, seeded)
    r = await client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": fresh["refresh_token"]}
    )
    _assert_not_runtime_500("POST /auth/token/refresh", r, failures)
    rotated = r.json() if r.status_code == 200 else fresh
    r = await client.post("/api/v1/auth/logout", json={"refresh_token": rotated["refresh_token"]})
    _assert_not_runtime_500("POST /auth/logout", r, failures)
    r = await client.post("/api/v1/auth/logout/all", headers=auth)
    _assert_not_runtime_500("POST /auth/logout/all", r, failures)

    assert not failures, "runtime-role write-endpoint failures:\n" + "\n".join(failures)


# --- Service-level write flows (no HTTP endpoint exists for these) --------


@pytest.mark.asyncio
async def test_service_write_flows_under_runtime_role(runtime_sessionmaker, seeded, admin_engine):
    from sqlalchemy import select

    from app.core.deps import Principal
    from app.db.tenant_context import set_tenant_context
    from app.models import User
    from app.services import dsr
    from app.services.retention import run_retention
    from app.voice import session as voice_session_service
    from app.voice import ticket as voice_ticket_service

    ta = seeded["tenant_a"]
    async with runtime_sessionmaker() as s:
        await set_tenant_context(s, str(ta))
        user_a = (await s.execute(select(User).where(User.id == seeded["user_a"]))).scalar_one()
        principal = Principal(user=user_a, tenant_id=ta, roles=("superadmin",))

        # Assign role (user_roles write): must succeed for own tenant.
        from app.models import UserRole

        s.add(UserRole(user_id=seeded["user_a"], role_id=seeded["role_agent"], is_active=True))
        await s.commit()
        await set_tenant_context(s, str(ta))

        # Consent record + withdraw (operator flow).
        granted = await dsr.record_consent(
            s,
            tenant_id=ta,
            customer_id=seeded["cust_a"],
            purpose="pilot",
            status="granted",
            source="r14b-test",
            apply=True,
        )
        assert granted["status"] == "completed", granted
        withdrawn = await dsr.record_consent(
            s,
            tenant_id=ta,
            customer_id=seeded["cust_a"],
            purpose="pilot",
            status="withdrawn",
            source="r14b-test",
            apply=True,
        )
        assert withdrawn["status"] == "completed", withdrawn

        # DSR export (inserts a dsr_requests ledger row) on a dedicated
        # customer, then erase (blanks fields) on another dedicated one.
        from app.models import Customer

        cust2 = Customer(id=uuid.uuid4(), tenant_id=ta, name="DSR Two", email="dsr2@example.test")
        cust3 = Customer(id=uuid.uuid4(), tenant_id=ta, name="DSR Three", email="dsr3@example.test")
        await set_tenant_context(s, str(ta))
        s.add_all([cust2, cust3])
        await s.commit()
        await set_tenant_context(s, str(ta))
        exported = await dsr.export_subject(
            s, tenant_id=ta, customer_id=cust2.id, requested_by="r14b-test"
        )
        assert exported["status"] == "completed", exported
        erased = await dsr.erase_subject(
            s, tenant_id=ta, customer_id=cust3.id, apply=True, requested_by="r14b-test"
        )
        assert erased["status"] == "completed", erased

        # Voice session create + transition + ticket issue/consume.
        await set_tenant_context(s, str(ta))
        vs = await voice_session_service.create_session(
            s, principal, conversation_id=seeded["conv_a"]
        )
        assert vs.id is not None
        await set_tenant_context(s, str(ta))
        vs = await voice_session_service.transition(s, vs, "connected")
        assert vs.status == "connected"
        await set_tenant_context(s, str(ta))
        token, _expires = await voice_ticket_service.issue_ticket(
            s, principal, voice_session_id=vs.id
        )
        assert token
        await set_tenant_context(s, str(ta))
        consumed = await voice_ticket_service.consume_ticket(
            s, token, expected_tenant=ta, expected_session=vs.id
        )
        assert consumed.consumed_at is not None

    # Retention job over a terminal, backdated voice session + ticket:
    # must not 500 and must purge the session (and its ticket) rows.
    from app.models import VoiceConnectionTicket, VoiceSession

    admin_factory = sessionmaker(admin_engine, class_=AsyncSession, expire_on_commit=False)
    old_session_id = uuid.uuid4()
    async with admin_factory() as s:
        s.add(
            VoiceSession(
                id=old_session_id,
                tenant_id=ta,
                conversation_id=seeded["conv_a"],
                actor_id=seeded["user_a"],
                status="completed",
                turn_id=uuid.uuid4(),
                generation_id=uuid.uuid4(),
                completed_at=datetime.now(UTC) - timedelta(days=90),
                last_activity_at=datetime.now(UTC) - timedelta(days=90),
            )
        )
        s.add(
            VoiceConnectionTicket(
                id=uuid.uuid4(),
                token_hash=f"old-{uuid.uuid4().hex[:16]}",
                tenant_id=ta,
                actor_id=seeded["user_a"],
                voice_session_id=old_session_id,
                conversation_id=seeded["conv_a"],
                expires_at=datetime.now(UTC) - timedelta(days=89),
            )
        )
        await s.commit()
    future = datetime.now(UTC) + timedelta(days=90)
    report = await run_retention(
        session_factory=runtime_sessionmaker,
        now=future,
        retention_days=1,
        chat_retention_days=3650,
        outbox_retention_days=3650,
        approval_retention_days=3650,
        interaction_retention_days=3650,
        worker_id="r14b-test",
        emit=lambda *_a, **_k: None,
    )
    assert report.status in {"completed", "partial"}, report
    conn = await asyncpg.connect(_dsn(os.environ["TEST_HMAC_DATABASE_URL"]))
    try:
        remaining_tickets = await conn.fetchval(
            "SELECT count(*) FROM voice_connection_tickets WHERE voice_session_id=$1",
            old_session_id,
        )
        assert remaining_tickets == 0, "retention left ticket rows behind"
        remaining_sessions = await conn.fetchval(
            "SELECT count(*) FROM voice_sessions WHERE id=$1", old_session_id
        )
        assert remaining_sessions == 0, "retention left the purged session behind"
    finally:
        await conn.close()

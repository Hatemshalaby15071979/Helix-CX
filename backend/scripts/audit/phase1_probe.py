"""Phase 1 audit probe: records observed runtime behaviour, not documentation claims.

Run:
    python scripts/audit/phase1_probe.py

Writes machine-readable evidence to scripts/audit/evidence/phase1_runtime_probe.json.
Uses an in-memory SQLite database and the real ASGI app (app.main:app).
No mocks of application logic are used; only the database URL is substituted.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

os.environ.setdefault("SECRET_KEY", "probe-secret-not-for-production")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.security import get_password_hash  # noqa: E402
from app.db import Base, get_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Approval,
    Customer,
    Document,
    Role,
    Tenant,
    User,
    UserRole,
)

RESULTS: list[dict] = []


def record(probe: str, expected: str, observed: object, verdict: str, note: str = "") -> None:
    RESULTS.append(
        {
            "probe": probe,
            "expected_secure_behaviour": expected,
            "observed": observed,
            "verdict": verdict,
            "note": note,
        }
    )


async def main() -> int:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_session] = override

    async with session_factory() as s:
        admin_role = Role(name="admin", description="admin", hierarchy=90, is_system_role=True)
        tenant_a = Tenant(name="Tenant A", domain="a.example", email="a@example.com")
        tenant_b = Tenant(name="Tenant B", domain="b.example", email="b@example.com")
        s.add_all([admin_role, tenant_a, tenant_b])
        await s.commit()

        user_a = User(
            tenant_id=tenant_a.id,
            email="agent-a@example.com",
            password_hash=get_password_hash("CorrectHorse1!"),
            full_name="Agent A",
            is_active=True,
        )
        s.add(user_a)
        await s.commit()
        s.add(UserRole(user_id=user_a.id, role_id=admin_role.id))

        customer_a = Customer(tenant_id=tenant_a.id, name="Customer A", business_name="Alpha")
        customer_b = Customer(tenant_id=tenant_b.id, name="Customer B", business_name="Beta")
        doc_b = Document(tenant_id=tenant_b.id, title="Tenant B secret", content="secret body")
        s.add_all([customer_a, customer_b, doc_b])
        await s.commit()

        approval_b = Approval(
            tenant_id=tenant_b.id,
            requester_id=user_a.id,
            action_type="tool_use",
            action_description="delete customer",
        )
        s.add(approval_b)
        await s.commit()

        ids = {
            "tenant_a": str(tenant_a.id),
            "tenant_b": str(tenant_b.id),
            "user_a": str(user_a.id),
            "customer_b": str(customer_b.id),
            "doc_b": str(doc_b.id),
            "approval_b": str(approval_b.id),
        }

    # raise_app_exceptions=False so unhandled 500s are recorded as observed behaviour
    # instead of aborting the probe.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://probe") as c:
        r = await c.get("/api/v1/customers", params={"tenant_id": ids["tenant_a"]})
        record(
            "UNAUTH_CUSTOMER_LIST",
            "401 without a bearer token",
            {"status": r.status_code, "rows": len(r.json()) if r.status_code == 200 else None},
            "FAIL" if r.status_code == 200 else "PASS",
            "No auth dependency is attached to the customers router.",
        )

        r = await c.get(f"/api/v1/customers/{ids['customer_b']}")
        record(
            "IDOR_CUSTOMER_READ",
            "404/403 for a customer owned by another tenant",
            {
                "status": r.status_code,
                "tenant_of_row": r.json().get("tenant_id") if r.status_code == 200 else None,
            },
            "FAIL" if r.status_code == 200 else "PASS",
            "get_customer filters by id only; no tenant predicate.",
        )

        r = await c.get(f"/api/v1/knowledge/{ids['doc_b']}")
        record(
            "IDOR_DOCUMENT_READ",
            "404/403 for a document owned by another tenant",
            {
                "status": r.status_code,
                "title": r.json().get("title") if r.status_code == 200 else None,
            },
            "FAIL" if r.status_code == 200 else "PASS",
            "get_document filters by id only.",
        )

        r = await c.post(
            f"/api/v1/approvals/{ids['approval_b']}/approve",
            params={"approver_id": ids["user_a"]},
        )
        record(
            "CROSS_TENANT_APPROVE",
            "401 without auth; 403 for a foreign-tenant approval",
            {"status": r.status_code, "body": r.text[:200]},
            "FAIL" if r.status_code in (200, 500) else "PASS",
            "approver_id is a client-supplied query parameter; no role or tenant check.",
        )

        record(
            "APPROVAL_MODEL_FIELD_MISMATCH",
            "approve() persists the decision",
            "approvals.py writes approved_by/approval_comment; "
            "Approval defines approver_id/approver_notes",
            "FAIL",
            "Static mismatch; confirmed by CROSS_TENANT_APPROVE response body.",
        )

        r = await c.post(
            "/api/v1/customers/create",
            json={"tenant_id": ids["tenant_a"], "business_name_ar": "شركة", "notes": "x"},
        )
        record(
            "CUSTOMER_FORM_CREATE",
            "201 and a persisted customer",
            {"status": r.status_code, "body": r.text[:200]},
            "PASS" if r.status_code == 201 else "FAIL",
            "Passes business_name_ar/notes to Customer(); the model has no such columns.",
        )

        r = await c.post(
            "/api/v1/customers",
            json={
                "tenant_id": ids["tenant_a"],
                "name": "Injected",
                "business_name": "Injected",
                "is_active": True,
                "customer_type": "individual",
                "status": "active",
                "preferred_language": "ar",
                "preferred_channel": "chat",
            },
        )
        record(
            "CREATE_CUSTOMER_NO_AUTH",
            "401 without auth; tenant taken from the token, not the body",
            {
                "status": r.status_code,
                "tenant_used": r.json().get("tenant_id") if r.status_code == 201 else None,
            },
            "FAIL" if r.status_code == 201 else "PASS",
            "tenant_id is accepted from the request body.",
        )

        r = await c.post(
            "/api/v1/token",
            data={"username": "agent-a@example.com", "password": "CorrectHorse1!"},
        )
        login_status = r.status_code
        access = r.json().get("access_token") if login_status == 200 else None
        refresh = r.json().get("refresh_token") if login_status == 200 else None
        record(
            "LOGIN",
            "200 with access and refresh tokens",
            {"status": login_status},
            "PASS" if login_status == 200 else "FAIL",
        )

        r = await c.get("/api/v1/me", headers={"Authorization": f"Bearer {access}"})
        record(
            "ME_WITH_VALID_ACCESS_TOKEN",
            "200 with the current user",
            {"status": r.status_code, "body": r.text[:160]},
            "PASS" if r.status_code == 200 else "FAIL",
            "get_current_user builds TokenData(**payload) but the JWT carries "
            "'sub', not 'user_id'.",
        )

        r = await c.get("/api/v1/me", headers={"Authorization": f"Bearer {refresh}"})
        record(
            "REFRESH_TOKEN_AS_ACCESS",
            "401: token type must be 'access'",
            {"status": r.status_code},
            "FAIL" if r.status_code == 200 else "PASS",
            "get_current_user never checks payload['type'].",
        )

        r1 = await c.post("/api/v1/token/refresh", params={"refresh_token": refresh})
        r2 = await c.post("/api/v1/token/refresh", params={"refresh_token": refresh})
        record(
            "REFRESH_ROTATION_REPLAY",
            "second use of a rotated refresh token is rejected",
            {"first": r1.status_code, "replay": r2.status_code},
            "FAIL" if r2.status_code == 200 else "PASS",
            "No jti/denylist: rotation issues new tokens but the old token stays valid.",
        )
        record(
            "REFRESH_FLOW_USABLE",
            "200 with a fresh access token for a valid refresh token",
            {"status": r1.status_code, "body": r1.text[:160]},
            "PASS" if r1.status_code == 200 else "FAIL",
            "payload['sub'] is a str compared against a UUID column; lookup fails.",
        )

        r = await c.get("/customers/list", params={"tenant_id": ids["tenant_a"]})
        record(
            "HTML_CUSTOMERS_LIST",
            "authenticated, tenant-scoped, returns persisted rows",
            {"status": r.status_code, "contains_alpha": "Alpha" in r.text},
            "FAIL",
            "Route returns a hardcoded empty list; no database access.",
        )

        r = await c.get(
            "/knowledge/search", params={"query": "secret", "tenant_id": ids["tenant_b"]}
        )
        record(
            "HTML_KNOWLEDGE_SEARCH",
            "returns real matching documents for the caller's tenant",
            {"status": r.status_code, "contains_fixture": "محتوى تجريبي" in r.text},
            "FAIL",
            "Returns a fabricated fixture string instead of querying the database.",
        )

        r = await c.post(
            "/customers/create", data={"tenant_id": ids["tenant_a"], "business_name_ar": "X"}
        )
        record(
            "HTML_CUSTOMER_CREATE",
            "persists the customer or returns an error",
            {"status": r.status_code, "success_marker": "تم حفظ العميل بنجاح" in r.text},
            "FAIL",
            "Returns a static success fragment; nothing is written.",
        )

        r = await c.get("/tools")
        record(
            "NAV_TOOLS_PAGE",
            "page exists (linked from the navbar)",
            {"status": r.status_code},
            "PASS" if r.status_code == 200 else "FAIL",
            "Navbar links to /tools but no HTML route is registered.",
        )

        r1 = await c.get("/api/v1/health")
        r2 = await c.get("/health")
        record(
            "HEALTH_PATHS",
            "documented path answers 200",
            {"api_v1": r1.status_code, "root_health": r2.status_code},
            "PASS" if r1.status_code == 200 else "FAIL",
            "Docker healthcheck and REPO_STRUCTURE.md disagree on the path.",
        )

        record(
            "SEMANTIC_SEARCH",
            "embedding similarity search over pgvector",
            "ILIKE on title/title_ar/content; no embedding call anywhere",
            "FAIL",
            "Static: grep for 'embedding' in app/api returns no read or write path.",
        )

    # --- Read back the approval to prove the decision was not persisted ----
    async with session_factory() as s:
        stored = await s.get(Approval, uuid.UUID(ids["approval_b"]))
        record(
            "APPROVAL_PERSISTENCE",
            "status=approved AND approver_id set",
            {"status": stored.status, "approver_id": str(stored.approver_id)},
            "PASS" if stored.approver_id is not None else "FAIL",
            "approved_by is set as a transient instance attribute; the column is approver_id.",
        )

    await engine.dispose()

    out = ROOT / "scripts" / "audit" / "evidence" / "phase1_runtime_probe.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "python": sys.version.split()[0],
        "app_entrypoint": "app.main:app",
        "database": "sqlite+aiosqlite:///:memory: (schema from Base.metadata, not migrations)",
        "probes": RESULTS,
        "summary": {
            "total": len(RESULTS),
            "fail": sum(1 for x in RESULTS if x["verdict"] == "FAIL"),
            "pass": sum(1 for x in RESULTS if x["verdict"] == "PASS"),
        },
    }
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    for row in RESULTS:
        print(f"[{row['verdict']:4}] {row['probe']}: {row['observed']}")
    print(f"\n{payload['summary']}")
    print(f"evidence: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

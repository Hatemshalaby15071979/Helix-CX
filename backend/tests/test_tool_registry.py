"""Tests for the typed tool registry and its deterministic dispatcher.

The properties under test are the ones the mission names: a strict allowlist,
typed arguments, permissions and tenant scope decided by the server, write
execution disabled, and an audit trail for every attempt.

Note: Vector retrieval tests require PostgreSQL with pgvector extension.
The search_knowledge test is automatically skipped when running against SQLite.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import select

from app.core.deps import Principal
from app.models import AuditEvent, Customer, Interaction, SupportCase, Tenant, User
from app.services.ingestion import ingest_document
from app.services.tool_registry import (
    REGISTRY,
    ToolArgumentError,
    ToolContext,
    ToolDisabledError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolPermissionError,
    UnknownToolError,
    dispatch_tool,
    tool_definitions,
)
from tests.fakes import BagOfWordsEmbedder

# Skip the retrieval-driven tests on SQLite (no pgvector support)
_IS_SQLITE = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:").startswith(
    "sqlite"
)
skip_if_sqlite = pytest.mark.skipif(_IS_SQLITE, reason="pgvector feature requires PostgreSQL")

REQUIRED_TOOLS = {
    "search_knowledge",
    "get_customer",
    "get_customer_history",
    "get_customer_cases",
    "create_support_case",
    "update_support_case",
    "request_approval",
    "create_escalation",
}


async def _user(session, tenant) -> User:
    user = User(
        email=f"agent-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Agent",
        password_hash="x",
        tenant_id=tenant.id,
        is_active=True,
    )
    session.add(user)
    await session.commit()
    return user


async def _principal(session, tenant, roles: tuple[str, ...] = ("agent",)) -> Principal:
    user = await _user(session, tenant)
    return Principal(user=user, tenant_id=tenant.id, roles=roles)


async def _customer(session, tenant, name: str = "عميل") -> Customer:
    customer = Customer(tenant_id=tenant.id, name=name, email=f"{uuid.uuid4().hex[:6]}@example.com")
    session.add(customer)
    await session.commit()
    return customer


class TestRegistry:
    def test_exactly_the_required_tools_are_registered(self) -> None:
        assert set(REGISTRY) == REQUIRED_TOOLS

    def test_every_spec_is_complete(self) -> None:
        for spec in REGISTRY.values():
            definition = spec.definition()
            assert definition["description"]
            assert definition["input_schema"]["type"] == "object"
            assert definition["output_schema"]["type"] == "object"
            assert definition["permission"]
            assert definition["audit_action"].startswith("tool.")
            assert definition["idempotency"]
            assert definition["tenant_scoped"] is True

    def test_approval_bound_tools_are_not_directly_dispatchable(self) -> None:
        write = {name for name, spec in REGISTRY.items() if spec.kind == "write"}
        assert write == {
            "create_support_case",
            "update_support_case",
            "request_approval",
            "create_escalation",
        }
        # The two tools that change a customer record are reachable only through
        # the approval workflow; the two that merely raise a task or escalate a
        # conversation authorise nothing and may be dispatched directly.
        for name in ("create_support_case", "update_support_case"):
            assert REGISTRY[name].requires_approval
            assert REGISTRY[name].enabled is False
        for name in ("request_approval", "create_escalation"):
            assert REGISTRY[name].requires_approval is False
            assert REGISTRY[name].enabled is True

    def test_read_tools_are_enabled(self) -> None:
        read = {name for name, spec in REGISTRY.items() if spec.kind == "read"}
        assert all(REGISTRY[name].enabled for name in read)

    def test_definitions_do_not_expose_the_handler(self) -> None:
        for definition in tool_definitions():
            assert "handler" not in definition
            assert "input_model" not in definition


class TestDispatchRejections:
    async def test_unknown_tool_is_rejected(self, db_session, test_tenant) -> None:
        principal = await _principal(db_session, test_tenant)
        ctx = ToolContext(session=db_session, principal=principal)
        with pytest.raises(UnknownToolError):
            await dispatch_tool(ctx, "drop_database", {})
        rows = (
            (
                await db_session.execute(
                    select(Interaction).where(Interaction.agent_id == principal.user_id)
                )
            )
            .scalars()
            .all()
        )
        assert rows == []

    async def test_disabled_write_tool_is_rejected(self, db_session, test_tenant) -> None:
        principal = await _principal(db_session, test_tenant, roles=("admin",))
        ctx = ToolContext(session=db_session, principal=principal)
        with pytest.raises(ToolDisabledError):
            await dispatch_tool(ctx, "create_support_case", {"customer_id": str(uuid.uuid4())})
        rows = (
            (
                await db_session.execute(
                    select(Interaction).where(Interaction.agent_id == principal.user_id)
                )
            )
            .scalars()
            .all()
        )
        assert rows == []

    async def test_enabled_approval_tool_is_still_not_dispatchable(
        self, db_session, test_tenant, monkeypatch
    ) -> None:
        import dataclasses

        principal = await _principal(db_session, test_tenant, roles=("admin",))
        ctx = ToolContext(session=db_session, principal=principal)
        monkeypatch.setitem(
            REGISTRY,
            "create_support_case",
            dataclasses.replace(REGISTRY["create_support_case"], enabled=True),
        )
        with pytest.raises(ToolDisabledError):
            await dispatch_tool(ctx, "create_support_case", {"customer_id": str(uuid.uuid4())})

    async def test_missing_permission_is_rejected(self, db_session, test_tenant) -> None:
        # No role, no permission: authorisation is deny-by-default.
        principal = await _principal(db_session, test_tenant, roles=())
        ctx = ToolContext(session=db_session, principal=principal)
        with pytest.raises(ToolPermissionError):
            await dispatch_tool(ctx, "get_customer", {"customer_id": str(uuid.uuid4())})

    async def test_invalid_arguments_are_rejected(self, db_session, test_tenant) -> None:
        principal = await _principal(db_session, test_tenant)
        ctx = ToolContext(session=db_session, principal=principal)
        with pytest.raises(ToolArgumentError):
            await dispatch_tool(ctx, "get_customer", {"customer_id": "not-a-uuid"})
        with pytest.raises(ToolArgumentError):
            await dispatch_tool(ctx, "get_customer", {})

    async def test_unknown_argument_key_is_rejected(self, db_session, test_tenant) -> None:
        principal = await _principal(db_session, test_tenant)
        ctx = ToolContext(session=db_session, principal=principal)
        with pytest.raises(ToolArgumentError):
            await dispatch_tool(
                ctx, "get_customer", {"customer_id": str(uuid.uuid4()), "role": "admin"}
            )

    async def test_server_controlled_fields_cannot_be_supplied(
        self, db_session, test_tenant
    ) -> None:
        principal = await _principal(db_session, test_tenant)
        ctx = ToolContext(session=db_session, principal=principal)
        for field in ("tenant_id", "actor_id", "approved"):
            with pytest.raises(ToolArgumentError):
                await dispatch_tool(
                    ctx, "get_customer", {"customer_id": str(uuid.uuid4()), field: "x"}
                )


class TestReadTools:
    async def test_get_customer_returns_the_record_and_audits(
        self, db_session, test_tenant
    ) -> None:
        principal = await _principal(db_session, test_tenant)
        customer = await _customer(db_session, test_tenant, name="سارة")
        ctx = ToolContext(session=db_session, principal=principal)

        execution = await dispatch_tool(ctx, "get_customer", {"customer_id": str(customer.id)})

        assert execution.output.customer_id == customer.id
        assert execution.output.name == "سارة"

        interaction = (
            await db_session.execute(
                select(Interaction).where(Interaction.id == execution.interaction_id)
            )
        ).scalar_one()
        assert interaction.status == "completed"
        assert interaction.tool_name == "get_customer"
        assert interaction.result["customer_id"] == str(customer.id)

        audit = (
            (
                await db_session.execute(
                    select(AuditEvent).where(
                        AuditEvent.action == "tool.get_customer",
                        AuditEvent.resource_id == str(execution.interaction_id),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(audit) == 1

    async def test_customer_from_another_tenant_is_not_found(self, db_session, test_tenant) -> None:
        other_tenant = Tenant(
            name="Other", domain=f"other-{uuid.uuid4().hex[:8]}.example.com", is_active=True
        )
        db_session.add(other_tenant)
        await db_session.commit()
        other = await _customer(db_session, other_tenant, name="غريب")
        principal = await _principal(db_session, test_tenant)
        ctx = ToolContext(session=db_session, principal=principal)

        with pytest.raises(ToolNotFoundError):
            await dispatch_tool(ctx, "get_customer", {"customer_id": str(other.id)})

        interaction = (
            await db_session.execute(
                select(Interaction).where(Interaction.agent_id == principal.user_id)
            )
        ).scalar_one()
        assert interaction.status == "failed"
        assert interaction.error_message == "customer not found"

    @skip_if_sqlite
    async def test_search_knowledge_is_tenant_scoped(self, db_session, test_tenant) -> None:
        principal = await _principal(db_session, test_tenant)
        await ingest_document(
            db_session,
            tenant_id=test_tenant.id,
            created_by=None,
            filename="policy.txt",
            data="مدة الاسترجاع 14 يوم.".encode(),
            embedder=BagOfWordsEmbedder(),
        )
        ctx = ToolContext(session=db_session, principal=principal, embedder=BagOfWordsEmbedder())

        execution = await dispatch_tool(ctx, "search_knowledge", {"query": "مدة الاسترجاع"})
        assert execution.output.hits
        assert all(hit.effective_from is not None for hit in execution.output.hits)

    async def test_get_customer_history_and_cases(self, db_session, test_tenant) -> None:
        principal = await _principal(db_session, test_tenant)
        customer = await _customer(db_session, test_tenant)
        ctx = ToolContext(session=db_session, principal=principal)

        history = await dispatch_tool(
            ctx, "get_customer_history", {"customer_id": str(customer.id)}
        )
        assert history.output.conversations == []

        db_session.add(
            SupportCase(
                tenant_id=test_tenant.id,
                customer_id=customer.id,
                case_number="CASE-1",
                subject="تأخر الطلب",
                description="الطلب متأخر",
            )
        )
        await db_session.commit()

        cases = await dispatch_tool(ctx, "get_customer_cases", {"customer_id": str(customer.id)})
        assert [case.case_number for case in cases.output.cases] == ["CASE-1"]


class TestHandlerFailure:
    async def test_handler_exception_becomes_a_typed_failure(
        self, db_session, test_tenant, monkeypatch
    ) -> None:
        principal = await _principal(db_session, test_tenant)
        ctx = ToolContext(session=db_session, principal=principal)

        async def boom(_ctx, _args):
            raise RuntimeError("unexpected")

        monkeypatch.setattr(
            "app.services.tool_registry.REGISTRY",
            {
                **REGISTRY,
                "get_customer": REGISTRY["get_customer"].__class__(
                    **{**REGISTRY["get_customer"].__dict__, "handler": boom}
                ),
            },
        )

        with pytest.raises(ToolExecutionError):
            await dispatch_tool(ctx, "get_customer", {"customer_id": str(uuid.uuid4())})

        interaction = (
            await db_session.execute(
                select(Interaction).where(Interaction.agent_id == principal.user_id)
            )
        ).scalar_one()
        assert interaction.status == "failed"
        assert "RuntimeError" in interaction.error_message

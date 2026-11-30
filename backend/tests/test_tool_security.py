"""Tests for tool-layer security controls.

The tool dispatcher enforces: allowlist, typed args, permissions from the
principal, server-controlled fields (tenant_id, actor_id, approved) are
rejected from user arguments, and write tools require approval and are
disabled for direct dispatch.
"""

from __future__ import annotations

import uuid

import pytest

from app.core.deps import Principal
from app.services.tool_registry import (
    REGISTRY,
    ToolArgumentError,
    ToolContext,
    ToolDisabledError,
    ToolKind,
    ToolPermissionError,
    UnknownToolError,
    dispatch_tool,
    get_tool,
)
from tests.fakes import DeterministicEmbedder


@pytest.fixture
def ctx(principal) -> ToolContext:
    from unittest.mock import AsyncMock, MagicMock

    session = MagicMock()
    session.commit = AsyncMock()
    return ToolContext(
        session=session,
        principal=principal,
        embedder=DeterministicEmbedder(),
    )


@pytest.fixture
def principal() -> Principal:
    return Principal(
        user=type("User", (), {"id": uuid.uuid4()}),
        tenant_id=uuid.uuid4(),
        roles=("agent",),
    )


class TestAllowlistAndTypedArgs:
    def test_exactly_required_tools_registered(self) -> None:
        expected = {
            "search_knowledge",
            "get_customer",
            "get_customer_history",
            "get_customer_cases",
            "create_support_case",
            "update_support_case",
            "request_approval",
            "create_escalation",
        }
        assert set(REGISTRY.keys()) == expected

    @pytest.mark.parametrize("name", list(REGISTRY.keys()))
    def test_every_tool_has_input_model(self, name: str) -> None:
        spec = get_tool(name)
        assert spec.input_model is not None

    @pytest.mark.parametrize("name", list(REGISTRY.keys()))
    def test_tool_definition_is_valid_openapi(self, name: str) -> None:
        spec = get_tool(name)
        definition = spec.definition()
        assert "name" in definition
        assert "description" in definition
        assert "input_schema" in definition
        assert "output_schema" in definition


class TestServerControlledFields:
    """tenant_id, actor_id, approved etc. must not be settable by the caller."""

    @pytest.mark.asyncio
    async def test_tenant_id_rejected(self, ctx) -> None:
        get_tool("search_knowledge")
        with pytest.raises(ToolArgumentError) as exc:
            await dispatch_tool(
                ctx, "search_knowledge", {"query": "test", "tenant_id": uuid.uuid4()}
            )
        assert "tenant_id" in str(exc.value)

    @pytest.mark.asyncio
    async def test_actor_id_rejected(self, ctx) -> None:
        get_tool("search_knowledge")
        with pytest.raises(ToolArgumentError) as exc:
            await dispatch_tool(
                ctx, "search_knowledge", {"query": "test", "actor_id": uuid.uuid4()}
            )
        assert "actor_id" in str(exc.value)

    @pytest.mark.asyncio
    async def test_approved_rejected(self, ctx) -> None:
        get_tool("request_approval")
        with pytest.raises(ToolArgumentError) as exc:
            await dispatch_tool(
                ctx, "request_approval", {"case_id": uuid.uuid4(), "approved": True}
            )
        assert "approved" in str(exc.value)


class TestWriteToolsRequireApproval:
    """Tools that mutate state (create, update, escalate) require approval and
    are not enabled for direct model dispatch."""

    @pytest.mark.asyncio
    async def test_create_support_case_requires_approval(self, ctx) -> None:
        spec = get_tool("create_support_case")
        assert spec.requires_approval is True
        assert spec.enabled is False  # not directly dispatchable
        with pytest.raises(ToolDisabledError):
            await dispatch_tool(
                ctx, "create_support_case", {"customer_id": uuid.uuid4(), "subject": "test"}
            )

    @pytest.mark.asyncio
    async def test_update_support_case_requires_approval(self, ctx) -> None:
        spec = get_tool("update_support_case")
        assert spec.requires_approval is True
        assert spec.enabled is False
        with pytest.raises(ToolDisabledError):
            await dispatch_tool(
                ctx, "update_support_case", {"case_id": uuid.uuid4(), "status": "open"}
            )

    @pytest.mark.asyncio
    async def test_create_escalation_is_enabled_agent_action(self, ctx) -> None:
        # create_escalation is a WRITE tool, but it is a safe routing action
        # (hand the conversation to a human queue): it is enabled for an
        # authenticated agent and does not require a separate approval step.
        # This reflects the Phase 3A-3F contract; it is not a Phase 3G change.
        spec = get_tool("create_escalation")
        assert spec.kind is ToolKind.WRITE
        assert spec.requires_approval is False
        assert spec.enabled is True

    @pytest.mark.asyncio
    async def test_read_only_tools_are_enabled(self, ctx) -> None:
        for name in (
            "search_knowledge",
            "get_customer",
            "get_customer_history",
            "get_customer_cases",
        ):
            spec = get_tool(name)
            assert spec.enabled is True
            assert spec.requires_approval is False


class TestPermissions:
    """The principal must hold the required permission."""

    @pytest.mark.asyncio
    async def test_missing_permission_raises(self, ctx) -> None:
        # The agent role does not have the "admin" permission required by some tools
        from app.core.deps import Principal

        low_principal = Principal(
            user=type("User", (), {"id": uuid.uuid4()}),
            tenant_id=uuid.uuid4(),
            roles=("customer",),  # no 'agent' role
        )
        low_ctx = ToolContext(
            session=ctx.session,
            principal=low_principal,
            embedder=ctx.embedder,
        )
        with pytest.raises(ToolPermissionError):
            await dispatch_tool(low_ctx, "search_knowledge", {"query": "test"})


class TestUnknownToolRejected:
    @pytest.mark.asyncio
    async def test_unknown_tool_raises(self, ctx) -> None:
        with pytest.raises(UnknownToolError):
            await dispatch_tool(ctx, "nonexistent_tool", {})

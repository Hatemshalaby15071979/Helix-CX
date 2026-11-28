"""Typed tool registry and deterministic dispatcher.

The model may *propose* a tool call; it may not perform one. Every proposal goes
through :func:`dispatch_tool`, which is the only path to a handler:

1. the name must be in the allowlist — anything else is rejected, not ignored;
2. the tool must be enabled for direct dispatch — a tool that requires approval
   is not, so the model can never run a write action on its own; that path is
   ``app.services.approvals.execute_approved``;
3. the caller's roles must grant every permission the tool requires;
4. the arguments must validate against the tool's Pydantic input schema, which
   forbids unknown keys;
5. the handler runs with the tenant taken from the authenticated principal, never
   from the arguments;
6. the attempt and its outcome are written to ``interactions`` and to the audit
   log.

A handler therefore cannot be reached with a tenant, an actor or an approval
flag chosen by the model. Those are properties of the caller, not parameters.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Principal
from app.core.permissions import Permission
from app.models import Interaction
from app.services import tool_handlers as handlers
from app.services.audit import record_event


class ToolKind(StrEnum):
    READ = "read"
    WRITE = "write"


class ToolError(Exception):
    """Base class for a rejected or failed tool call.

    ``code`` is stable and machine-readable; the message is for a human.
    """

    code = "tool_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UnknownToolError(ToolError):
    code = "unknown_tool"


class ToolDisabledError(ToolError):
    code = "tool_disabled"


class ToolPermissionError(ToolError):
    code = "permission_denied"


class ToolArgumentError(ToolError):
    code = "invalid_arguments"


class ToolNotFoundError(ToolError):
    code = "not_found"


class ToolExecutionError(ToolError):
    code = "execution_failed"


@dataclass(frozen=True)
class ToolContext:
    """Everything a handler is allowed to see."""

    session: AsyncSession
    principal: Principal
    embedder: Any = None


@dataclass(frozen=True)
class ToolSpec:
    """The contract for one tool."""

    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    permission: Permission
    kind: ToolKind
    audit_action: str
    requires_approval: bool = False
    idempotency: str = "not_required"
    tenant_scoped: bool = True
    enabled: bool = True
    handler: Callable[[ToolContext, Any], Awaitable[BaseModel]] | None = None
    error_codes: tuple[str, ...] = field(
        default=(
            UnknownToolError.code,
            ToolDisabledError.code,
            ToolPermissionError.code,
            ToolArgumentError.code,
            ToolNotFoundError.code,
            ToolExecutionError.code,
        )
    )

    def definition(self) -> dict:
        """JSON-schema view for a model or a UI, with no executable surface."""
        return {
            "name": self.name,
            "description": self.description,
            "kind": self.kind.value,
            "enabled": self.enabled,
            "requires_approval": self.requires_approval,
            "idempotency": self.idempotency,
            "tenant_scoped": self.tenant_scoped,
            "permission": self.permission.value,
            "input_schema": self.input_model.model_json_schema(),
            "output_schema": self.output_model.model_json_schema(),
            "audit_action": self.audit_action,
            "error_codes": list(self.error_codes),
        }


def _specs() -> dict[str, ToolSpec]:
    return {
        "search_knowledge": ToolSpec(
            name="search_knowledge",
            description="Search the tenant knowledge base for passages relevant to a query.",
            input_model=handlers.SearchKnowledgeInput,
            output_model=handlers.SearchKnowledgeOutput,
            permission=Permission.DOCUMENT_READ,
            kind=ToolKind.READ,
            audit_action="tool.search_knowledge",
            handler=handlers.search_knowledge,
        ),
        "get_customer": ToolSpec(
            name="get_customer",
            description="Read one customer record from the caller's tenant.",
            input_model=handlers.GetCustomerInput,
            output_model=handlers.CustomerOutput,
            permission=Permission.CUSTOMER_READ,
            kind=ToolKind.READ,
            audit_action="tool.get_customer",
            handler=handlers.get_customer,
        ),
        "get_customer_history": ToolSpec(
            name="get_customer_history",
            description="List a customer's recent conversations, newest first.",
            input_model=handlers.GetCustomerHistoryInput,
            output_model=handlers.CustomerHistoryOutput,
            permission=Permission.CONVERSATION_READ,
            kind=ToolKind.READ,
            audit_action="tool.get_customer_history",
            handler=handlers.get_customer_history,
        ),
        "get_customer_cases": ToolSpec(
            name="get_customer_cases",
            description="List a customer's support cases, newest first.",
            input_model=handlers.GetCustomerCasesInput,
            output_model=handlers.CustomerCasesOutput,
            permission=Permission.CUSTOMER_READ,
            kind=ToolKind.READ,
            audit_action="tool.get_customer_cases",
            handler=handlers.get_customer_cases,
        ),
        "create_support_case": ToolSpec(
            name="create_support_case",
            description="Open a support case for a customer.",
            input_model=handlers.CreateSupportCaseInput,
            output_model=handlers.CreateSupportCaseOutput,
            permission=Permission.CUSTOMER_WRITE,
            kind=ToolKind.WRITE,
            audit_action="tool.create_support_case",
            requires_approval=True,
            idempotency="required: client key, unique per tenant",
            enabled=False,
            handler=handlers.create_support_case,
        ),
        "update_support_case": ToolSpec(
            name="update_support_case",
            description="Change the status, priority, assignee or resolution of a case.",
            input_model=handlers.UpdateSupportCaseInput,
            output_model=handlers.UpdateSupportCaseOutput,
            permission=Permission.CUSTOMER_WRITE,
            kind=ToolKind.WRITE,
            audit_action="tool.update_support_case",
            requires_approval=True,
            idempotency="required: case id + expected version",
            enabled=False,
            handler=handlers.update_support_case,
        ),
        "request_approval": ToolSpec(
            name="request_approval",
            description="Ask a human to authorise a sensitive action.",
            input_model=handlers.RequestApprovalInput,
            output_model=handlers.RequestApprovalOutput,
            permission=Permission.APPROVAL_REQUEST,
            kind=ToolKind.WRITE,
            audit_action="tool.request_approval",
            requires_approval=False,
            idempotency="required: client key",
            enabled=True,
            handler=handlers.request_approval,
        ),
        "create_escalation": ToolSpec(
            name="create_escalation",
            description="Escalate a conversation to a human queue.",
            input_model=handlers.CreateEscalationInput,
            output_model=handlers.CreateEscalationOutput,
            permission=Permission.CONVERSATION_ESCALATE,
            kind=ToolKind.WRITE,
            audit_action="tool.create_escalation",
            requires_approval=False,
            idempotency="required: conversation id",
            enabled=True,
            handler=handlers.create_escalation,
        ),
    }


REGISTRY: dict[str, ToolSpec] = _specs()

_SERVER_CONTROLLED = frozenset({"tenant_id", "tenant", "actor_id", "user_id", "approved"})


def get_tool(name: str) -> ToolSpec:
    """Return the spec for ``name`` or raise :class:`UnknownToolError`."""
    spec = REGISTRY.get(name)
    if spec is None:
        raise UnknownToolError(f"unknown tool: {name!r}")
    return spec


def tool_definitions() -> list[dict]:
    """All tool contracts, for a model prompt or a UI."""
    return [spec.definition() for spec in REGISTRY.values()]


@dataclass(frozen=True)
class ToolExecution:
    tool: str
    output: BaseModel
    interaction_id: uuid.UUID
    duration_ms: int


async def _record_denial(ctx: ToolContext, name: str, error: ToolError) -> None:
    await record_event(
        ctx.session,
        tenant_id=ctx.principal.tenant_id,
        actor_id=ctx.principal.user_id,
        action="tool.denied",
        resource_type="tool",
        resource_id=name,
        description=f"tool call rejected: {error.code}",
        details={"tool": name, "code": error.code, "message": error.message},
        severity="warning",
        actor_type="ai",
    )
    await ctx.session.commit()


async def dispatch_tool(
    ctx: ToolContext,
    name: str,
    arguments: dict | None = None,
) -> ToolExecution:
    """Validate, authorise and execute one tool call.

    Raises a :class:`ToolError` subclass for every rejection; never returns a
    partial result.
    """
    arguments = arguments or {}
    try:
        spec = get_tool(name)
    except UnknownToolError as exc:
        await _record_denial(ctx, name, exc)
        raise

    if not spec.enabled:
        error = ToolDisabledError(f"{name} is registered but not enabled for direct dispatch")
        await _record_denial(ctx, name, error)
        raise error

    # Defence in depth: even if a sensitive tool were enabled by mistake, it is
    # still not reachable from the model. Only the approval workflow may run it.
    if spec.requires_approval:
        error = ToolDisabledError(f"{name} requires approval and cannot be dispatched directly")
        await _record_denial(ctx, name, error)
        raise error

    if not ctx.principal.can(spec.permission):
        error = ToolPermissionError(f"missing permission: {spec.permission.value}")
        await _record_denial(ctx, name, error)
        raise error

    reserved = _SERVER_CONTROLLED.intersection(arguments)
    if reserved:
        error = ToolArgumentError(
            f"arguments may not set server-controlled fields: {', '.join(sorted(reserved))}"
        )
        await _record_denial(ctx, name, error)
        raise error

    try:
        args = spec.input_model.model_validate(arguments)
    except ValidationError as exc:
        error = ToolArgumentError(
            "; ".join(
                f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                for item in exc.errors()
            )
        )
        await _record_denial(ctx, name, error)
        raise error from exc

    interaction = Interaction(
        tenant_id=ctx.principal.tenant_id,
        agent_id=ctx.principal.user_id,
        tool_name=spec.name,
        tool_description=spec.description,
        tool_parameters=args.model_dump(mode="json"),
        status="running",
        requires_approval=spec.requires_approval,
        started_at=datetime.now(UTC),
    )
    ctx.session.add(interaction)
    await ctx.session.flush()

    started = time.perf_counter()
    try:
        if spec.handler is None:  # pragma: no cover - guarded by ``enabled``
            raise ToolExecutionError(f"{name} has no handler")
        output = await spec.handler(ctx, args)
    except LookupError as exc:
        await _fail(ctx, interaction, ToolNotFoundError(str(exc)), started)
        raise ToolNotFoundError(str(exc)) from exc
    except ToolError:
        raise
    except Exception as exc:  # noqa: BLE001 - converted to a typed outcome
        await _fail(ctx, interaction, ToolExecutionError(type(exc).__name__), started)
        raise ToolExecutionError(f"{name} failed: {type(exc).__name__}") from exc

    duration_ms = int((time.perf_counter() - started) * 1000)
    interaction.status = "completed"
    interaction.completed_at = datetime.now(UTC)
    interaction.duration_ms = duration_ms
    interaction.result = output.model_dump(mode="json")

    await record_event(
        ctx.session,
        tenant_id=ctx.principal.tenant_id,
        actor_id=ctx.principal.user_id,
        action=spec.audit_action,
        resource_type="tool",
        resource_id=str(interaction.id),
        description=f"{spec.name} completed",
        details={
            "tool": spec.name,
            "interaction_id": str(interaction.id),
            "duration_ms": duration_ms,
            "arguments": args.model_dump(mode="json"),
        },
        actor_type="ai",
    )
    await ctx.session.commit()

    return ToolExecution(
        tool=spec.name,
        output=output,
        interaction_id=interaction.id,
        duration_ms=duration_ms,
    )


async def _fail(
    ctx: ToolContext, interaction: Interaction, error: ToolError, started: float
) -> None:
    interaction.status = "failed"
    interaction.completed_at = datetime.now(UTC)
    interaction.duration_ms = int((time.perf_counter() - started) * 1000)
    interaction.error_message = error.message
    await record_event(
        ctx.session,
        tenant_id=ctx.principal.tenant_id,
        actor_id=ctx.principal.user_id,
        action="tool.failed",
        resource_type="tool",
        resource_id=str(interaction.id),
        description=f"tool failed: {error.code}",
        details={"tool": interaction.tool_name, "code": error.code, "message": error.message},
        severity="error",
        actor_type="ai",
    )
    await ctx.session.commit()

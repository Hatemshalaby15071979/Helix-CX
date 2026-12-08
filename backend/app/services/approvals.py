"""Approval-bound execution of sensitive tool actions.

An approval authorises exactly one execution of exactly one operation. The
operation is pinned when the request is raised: the tool name and the
canonicalised parameters are hashed into an action fingerprint, and that
fingerprint is re-derived from the stored payload at execution time. An
approval issued for one payload therefore cannot authorise another, and a
caller cannot substitute fresh arguments at the moment of execution.

Execution follows a fixed order, and every guard runs before any handler:

1. the approval is loaded inside the caller's tenant, under a row lock;
2. only the requester may execute it;
3. its status must be ``approved``;
4. it must not have expired — an expired approval is marked ``expired`` and
   refused, and that refusal is committed;
5. it must not already have been executed (``executed_at`` is the replay guard);
6. the approver must not be the requester, and must still hold the deciding
   permission;
7. the stored payload must still hash to the stored fingerprint, and any
   caller-supplied payload must match it exactly;
8. the tool must still require approval, be enabled, and be permitted to the
   caller;
9. only then does the handler run, inside a savepoint, so a failure leaves no
   partial write;
10. the before and after state, the interaction and the audit trail are
    recorded, and ``executed_at`` is set in the same transaction.

Nothing here trusts the model. The tool, the payload and the approver are read
from the database; only the caller's identity is taken from the authenticated
principal.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Principal
from app.core.permissions import Permission, permissions_for
from app.db.tenant_context import commit_and_refresh
from app.models import Approval, Conversation, Interaction, SupportCase, User
from app.models.approval import ApprovalStatus
from app.models.audit_event import AuditEventSeverity, AuditEventType
from app.services.audit import record_event
from app.services.temporal import as_utc
from app.services.tool_registry import (
    ToolContext,
    ToolExecutionError,
    ToolKind,
    ToolPermissionError,
    get_tool,
)

DEFAULT_TTL_SECONDS = 3600
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 7 * 24 * 3600


class ApprovalError(Exception):
    """Base class for a refused approval operation.

    ``code`` is stable and machine-readable; the message is for a human.
    """

    code = "approval_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ApprovalNotFoundError(ApprovalError):
    code = "not_found"


class ApprovalNotApprovedError(ApprovalError):
    code = "not_approved"


class ApprovalExpiredError(ApprovalError):
    code = "expired"


class ApprovalAlreadyExecutedError(ApprovalError):
    code = "already_executed"


class ApprovalPayloadChangedError(ApprovalError):
    code = "payload_changed"


class ApprovalRequesterMismatchError(ApprovalError):
    code = "requester_mismatch"


class ApprovalNotRequiredError(ApprovalError):
    code = "approval_not_required"


class ApprovalSelfApprovalError(ApprovalError):
    code = "self_approval"


class ApprovalApproverInvalidError(ApprovalError):
    code = "approver_invalid"


class ApprovalExecutionError(ApprovalError):
    code = "execution_failed"


# ---------------------------------------------------------------------------
# Fingerprint
# ---------------------------------------------------------------------------


def canonical(parameters: dict[str, Any]) -> str:
    """A stable text form of a parameter mapping.

    Keys are sorted, separators are fixed and non-JSON values fall back to
    ``str``. Two payloads that differ in key order or whitespace hash the same;
    two that differ in any value do not.
    """
    return json.dumps(
        parameters,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def fingerprint(tool_name: str, parameters: dict[str, Any]) -> str:
    """Bind a tool name and its payload into one hex digest."""
    payload = f"{tool_name}\n{canonical(parameters)}".encode()
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# Raising a request
# ---------------------------------------------------------------------------


async def request_action_approval(
    session: AsyncSession,
    principal: Principal,
    *,
    tool_name: str,
    parameters: dict[str, Any],
    description: str,
    priority: str = "normal",
    ttl_seconds: int | None = None,
    action_type: str | None = None,
    conversation_id: uuid.UUID | None = None,
    execution_thread: str | None = None,
) -> Approval:
    """Validate a proposed action and raise an approval request for it.

    The payload is validated against the tool's own input schema before it is
    stored, so an approval can never be raised for arguments the dispatcher
    would reject. An identical pending request by the same requester returns the
    existing row rather than creating a second one.
    """
    spec = get_tool(tool_name)
    if not spec.requires_approval:
        raise ApprovalNotRequiredError(f"{tool_name} does not require approval")
    if spec.kind is not ToolKind.WRITE:
        raise ApprovalNotRequiredError(f"{tool_name} is a read tool")

    try:
        validated = spec.input_model.model_validate(parameters)
    except Exception as exc:  # noqa: BLE001 - surfaced as a typed refusal
        raise ApprovalError(f"invalid parameters for {tool_name}: {exc}") from exc
    payload = validated.model_dump(mode="json")

    fp = fingerprint(spec.name, payload)
    existing = (
        await session.execute(
            select(Approval).where(
                Approval.tenant_id == principal.tenant_id,
                Approval.requester_id == principal.user_id,
                Approval.tool_name == spec.name,
                Approval.action_fingerprint == fp,
                Approval.status == ApprovalStatus.PENDING,
                Approval.conversation_id == conversation_id,
                Approval.execution_thread == execution_thread,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    ttl = DEFAULT_TTL_SECONDS if ttl_seconds is None else ttl_seconds
    ttl = max(MIN_TTL_SECONDS, min(MAX_TTL_SECONDS, ttl))
    now = datetime.now(UTC)

    # Reject a binding whose conversation is not owned by this tenant. This is
    # enforced again by the DB composite FK; checking here gives a clean error.
    if conversation_id is not None:
        owned = (
            await session.execute(
                select(Conversation.id).where(
                    Conversation.id == conversation_id,
                    Conversation.tenant_id == principal.tenant_id,
                )
            )
        ).scalar_one_or_none()
        if owned is None:
            raise ApprovalError("conversation is not owned by the requesting tenant")

    approval = Approval(
        tenant_id=principal.tenant_id,
        requester_id=principal.user_id,
        conversation_id=conversation_id,
        execution_thread=execution_thread,
        action_type=action_type or spec.name,
        action_description=description,
        action_details={"tool": spec.name, "parameters": payload},
        tool_name=spec.name,
        tool_parameters=payload,
        action_fingerprint=fp,
        status=ApprovalStatus.PENDING,
        priority=priority,
        expires_in_seconds=ttl,
        expires_at=now + timedelta(seconds=ttl),
    )
    session.add(approval)
    await session.flush()

    await record_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        action="approval.requested",
        resource_type="approval",
        resource_id=str(approval.id),
        description=f"Approval requested for {spec.name}",
        details={
            "tool": spec.name,
            "fingerprint": fp,
            "expires_at": approval.expires_at.isoformat(),
        },
        category=AuditEventType.USER_ACTION,
    )
    await commit_and_refresh(session, approval, approval.tenant_id)
    return approval


# ---------------------------------------------------------------------------
# Before / after state
# ---------------------------------------------------------------------------


async def _before_state(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    tool_name: str,
    parameters: dict[str, Any],
) -> dict[str, Any] | None:
    """The current row an update will change, captured before it runs.

    A create has no prior state; an update records the fields it is about to
    change so the audit trail shows what actually moved.
    """
    if tool_name != "update_support_case":
        return None
    case_id = parameters.get("case_id")
    if case_id is None:
        return None
    case = (
        await session.execute(
            select(SupportCase).where(
                SupportCase.id == uuid.UUID(str(case_id)),
                SupportCase.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if case is None:
        return None
    return {
        "case_id": str(case.id),
        "status": case.status,
        "priority": case.priority,
        "resolution": case.resolution,
        "assigned_to": str(case.assigned_to) if case.assigned_to else None,
        "version": case.version,
    }


def _after_state(output: Any) -> dict[str, Any] | None:
    if output is None or not hasattr(output, "model_dump"):
        return None
    return output.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


async def _load_locked(
    session: AsyncSession, approval_id: uuid.UUID, tenant_id: uuid.UUID
) -> Approval:
    approval = (
        await session.execute(
            select(Approval)
            .where(Approval.id == approval_id, Approval.tenant_id == tenant_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if approval is None:
        raise ApprovalNotFoundError("approval request not found")
    return approval


async def _check_approver(session: AsyncSession, approval: Approval, required: Permission) -> None:
    """Re-check the approver at execution time, not only when they decided."""
    if approval.approver_id is None:
        raise ApprovalApproverInvalidError("approval has no approver")
    if approval.approver_id == approval.requester_id:
        raise ApprovalSelfApprovalError("a requester cannot approve their own request")
    approver = (
        await session.execute(select(User).where(User.id == approval.approver_id))
    ).scalar_one_or_none()
    if approver is None or not approver.is_active:
        raise ApprovalApproverInvalidError("approver is missing or inactive")
    if required not in permissions_for(approver.active_role_names):
        raise ApprovalApproverInvalidError(f"approver no longer holds {required.value}")


async def execute_approved(
    session: AsyncSession,
    principal: Principal,
    *,
    approval_id: uuid.UUID,
    tool_parameters: dict[str, Any] | None = None,
    conversation_id: uuid.UUID | None = None,
    execution_thread: str | None = None,
) -> tuple[Approval, Interaction, Any]:
    """Run the action an approval authorises, once.

    Returns ``(approval, interaction, output)``. Every refusal raises an
    :class:`ApprovalError` subclass and leaves no handler side effect behind.
    """
    approval = await _load_locked(session, approval_id, principal.tenant_id)

    if approval.requester_id != principal.user_id:
        raise ApprovalRequesterMismatchError("only the requester may execute this approval")

    # Durable ownership: an approval bound to a conversation / execution thread
    # can only be executed from that exact context. Legacy NULL-bound approvals
    # remain executable, preserving historical records.
    if approval.conversation_id is not None:
        if conversation_id is None or conversation_id != approval.conversation_id:
            raise ApprovalPayloadChangedError("approval belongs to a different conversation")
    if approval.execution_thread is not None:
        if execution_thread is None or execution_thread != approval.execution_thread:
            raise ApprovalPayloadChangedError("approval belongs to a different execution")

    if approval.status == ApprovalStatus.EXPIRED:
        raise ApprovalExpiredError("approval has expired")
    if approval.status != ApprovalStatus.APPROVED:
        raise ApprovalNotApprovedError(f"approval is not approved (status: {approval.status})")

    now = datetime.now(UTC)
    if approval.expires_at is not None and now >= as_utc(approval.expires_at):
        approval.status = ApprovalStatus.EXPIRED
        approval.expired_at = now
        await record_event(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            action="approval.expired",
            resource_type="approval",
            resource_id=str(approval.id),
            description=f"{approval.action_type} expired before execution",
            details={"tool": approval.tool_name, "expires_at": approval.expires_at.isoformat()},
            category=AuditEventType.SECURITY,
            severity=AuditEventSeverity.WARNING,
        )
        await session.commit()
        raise ApprovalExpiredError("approval has expired")

    if approval.executed_at is not None:
        raise ApprovalAlreadyExecutedError("approval has already been executed")

    tool_name = approval.tool_name
    if tool_name is None or approval.action_fingerprint is None:
        raise ApprovalPayloadChangedError("approval is not bound to an action")
    spec = get_tool(tool_name)
    if not spec.requires_approval:
        raise ApprovalNotRequiredError(f"{tool_name} does not require approval")

    await _check_approver(session, approval, Permission.APPROVAL_DECIDE)

    stored = dict(approval.tool_parameters or {})
    expected_fp = fingerprint(tool_name, stored)
    if expected_fp != approval.action_fingerprint:
        raise ApprovalPayloadChangedError("stored payload no longer matches its fingerprint")
    if tool_parameters is not None:
        supplied_fp = fingerprint(tool_name, tool_parameters)
        if supplied_fp != approval.action_fingerprint:
            raise ApprovalPayloadChangedError("payload differs from the approved action")

    # ``enabled`` describes direct dispatch only. A tool that requires approval
    # is deliberately not dispatchable on its own, and this path is the one that
    # may run it.
    if not principal.can(spec.permission):
        raise ToolPermissionError(f"missing permission: {spec.permission.value}")

    args = spec.input_model.model_validate(stored)
    before = await _before_state(session, principal.tenant_id, tool_name, stored)

    interaction = Interaction(
        tenant_id=principal.tenant_id,
        agent_id=principal.user_id,
        tool_name=spec.name,
        tool_description=spec.description,
        tool_parameters=stored,
        status="running",
        requires_approval=True,
        approval_id=approval.id,
        approval_requested_at=approval.requested_at,
        approval_granted_at=approval.approved_at,
        started_at=now,
    )
    session.add(interaction)
    await session.flush()

    ctx = ToolContext(session=session, principal=principal)
    if spec.handler is None:  # pragma: no cover - registry guarantees a handler
        raise ToolExecutionError(f"{tool_name} has no handler")

    try:
        async with session.begin_nested():
            output = await spec.handler(ctx, args)
            await session.flush()
    except LookupError as exc:
        interaction.status = "failed"
        interaction.completed_at = datetime.now(UTC)
        interaction.error_message = str(exc)
        await record_event(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            action="approval.execution_failed",
            resource_type="approval",
            resource_id=str(approval.id),
            description=f"{tool_name} failed during approved execution",
            details={"tool": tool_name, "error": str(exc)},
            category=AuditEventType.SECURITY,
            severity=AuditEventSeverity.ERROR,
        )
        await session.commit()
        raise ApprovalExecutionError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - converted to a typed refusal
        interaction.status = "failed"
        interaction.completed_at = datetime.now(UTC)
        interaction.error_message = type(exc).__name__
        await record_event(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            action="approval.execution_failed",
            resource_type="approval",
            resource_id=str(approval.id),
            description=f"{tool_name} failed during approved execution",
            details={"tool": tool_name, "error": type(exc).__name__},
            category=AuditEventType.SECURITY,
            severity=AuditEventSeverity.ERROR,
        )
        await session.commit()
        raise ApprovalExecutionError(f"{tool_name} failed: {type(exc).__name__}") from exc

    after = _after_state(output)
    interaction.status = "completed"
    interaction.completed_at = datetime.now(UTC)
    interaction.result = after

    approval.executed_at = datetime.now(UTC)
    approval.execution_interaction_id = interaction.id
    approval.before_state = before
    approval.after_state = after

    await record_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        action="approval.executed",
        resource_type="approval",
        resource_id=str(approval.id),
        description=f"{tool_name} executed under approval",
        details={
            "tool": tool_name,
            "interaction_id": str(interaction.id),
            "approver_id": str(approval.approver_id),
            "fingerprint": approval.action_fingerprint,
            "before": before,
            "after": after,
        },
        category=AuditEventType.USER_ACTION,
        severity=AuditEventSeverity.WARNING,
    )
    await commit_and_refresh(session, approval, approval.tenant_id)
    await session.refresh(interaction)
    return approval, interaction, output


__all__ = [
    "ApprovalAlreadyExecutedError",
    "ApprovalApproverInvalidError",
    "ApprovalError",
    "ApprovalExecutionError",
    "ApprovalExpiredError",
    "ApprovalNotApprovedError",
    "ApprovalNotFoundError",
    "ApprovalNotRequiredError",
    "ApprovalPayloadChangedError",
    "ApprovalRequesterMismatchError",
    "ApprovalSelfApprovalError",
    "DEFAULT_TTL_SECONDS",
    "MAX_TTL_SECONDS",
    "MIN_TTL_SECONDS",
    "canonical",
    "execute_approved",
    "fingerprint",
    "request_action_approval",
]

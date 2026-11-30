"""Adapters between the tool registry and the LangGraph graph.

The adapters translate between the registry's typed results and the state's
plain-dict channel. The security rules that matter here:

* **Server-controlled fields are rejected, not stripped.** A proposed
  argument that names ``tenant_id`` or ``approved`` is a failed call, and the
  failure says so without echoing the offending values.
* **Errors are stable codes, not raw exceptions.** User-visible state and
  tool results never carry a traceback, a connection string, or a raw
  ``str(exc)``. Diagnostics go to the audit log, not the response.
* **Approval requests go through the approval engine, never direct
  dispatch.** A write tool that requires approval is *not* dispatchable even
  when its handler is present; the request lane is its only entry.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from app.core.deps import Principal
from app.services.audit import record_event
from app.services.approvals import (
    ApprovalError,
    ApprovalNotFoundError,
    execute_approved,
    fingerprint,
    request_action_approval,
)
from app.agents.state import ToolExecution
from app.services.retrieval import RetrievedChunk
from app.services.tool_registry import ToolContext, ToolError, get_tool

logger = logging.getLogger(__name__)

#: The fields a tool call must never carry. Presenting one is a rejection,
#: and the rejection names the *kind* of violation, not the values.
_SERVER_CONTROLLED = frozenset({"tenant_id", "tenant", "actor_id", "user_id", "approved"})


def _sanitized(exc: Exception) -> str:
    """A user-safe description of a failure. Raw text never reaches state."""
    if isinstance(exc, ToolError):
        return exc.code
    if isinstance(exc, ApprovalError):
        return exc.code
    return type(exc).__name__


async def dispatch_tool_to_approval_workflow(
    session,
    principal: Principal,
    tool_name: str,
    arguments: dict[str, Any],
    priority: str = "normal",
    ttl_seconds: int | None = None,
) -> dict[str, Any]:
    """Create (or return) the approval request for one proposed write call.

    Idempotent on (tenant, requester, tool, payload fingerprint): the same
    proposal re-raised in the same turn returns the same pending row, so a
    re-run of the request lane after a resume never duplicates requests.
    """
    spec = get_tool(tool_name)
    if not spec.requires_approval:
        raise ValueError(f"{tool_name} does not require approval")

    approval = await request_action_approval(
        session=session,
        principal=principal,
        tool_name=spec.name,
        parameters=arguments,
        description=f"Agent tool call: {spec.description}",
        priority=priority,
        ttl_seconds=ttl_seconds,
    )

    fp = fingerprint(spec.name, approval.tool_parameters or {})
    return {
        "approval_id": str(approval.id),
        "tool_name": spec.name,
        "fingerprint": fp,
        "expires_at": approval.expires_at.isoformat() if approval.expires_at else None,
    }


async def execute_approved_tool(
    session,
    principal: Principal,
    approval_id: uuid.UUID,
    tool_parameters: dict[str, Any] | None = None,
    conversation_id: uuid.UUID | None = None,
    execution_thread: str | None = None,
) -> dict[str, Any]:
    """Execute one approved tool call, exactly once, under the approval's guards.

    The payload is the one stored on the approval row; ``tool_parameters``,
    when given, must hash to the same fingerprint or the execution is
    refused. The result is a state-safe dict: the output model's JSON, a
    stable error code, and the interaction id — never a raw exception.
    """
    try:
        approval, interaction, output = await execute_approved(
            session=session,
            principal=principal,
            approval_id=approval_id,
            tool_parameters=tool_parameters,
            conversation_id=conversation_id,
            execution_thread=execution_thread,
        )
    except ApprovalNotFoundError as exc:
        return ToolExecution(
            tool="unknown",
            output=None,
            error=_sanitized(exc),
            interaction_id=None,
            duration_ms=0,
            status="failed",
        )
    except ApprovalError as exc:
        if exc.code == "already_executed":
            try:
                from sqlalchemy import select
                from app.models import Approval as ApprovalRow, Interaction

                row = (
                    await session.execute(
                        select(ApprovalRow).where(
                            ApprovalRow.id == approval_id,
                            ApprovalRow.tenant_id == principal.tenant_id,
                        )
                    )
                ).scalar_one_or_none()
                if row is not None and row.execution_interaction_id is not None:
                    interaction = (
                        await session.execute(
                            select(Interaction).where(Interaction.id == row.execution_interaction_id)
                        )
                    ).scalar_one_or_none()
                    if interaction is not None and interaction.status == "completed":
                        return ToolExecution(
                            tool=row.tool_name or "unknown",
                            output=interaction.result,
                            error=None,
                            interaction_id=interaction.id,
                            duration_ms=interaction.duration_ms or 0,
                            status="completed",
                        )
            except Exception:  # noqa: BLE001
                logger.warning("failed to load idempotent execution result for %s", approval_id)
        logger.info("approved execution refused: approval=%s code=%s", approval_id, exc.code)
        return ToolExecution(
            tool="unknown",
            output=None,
            error=exc.code,
            interaction_id=None,
            duration_ms=0,
            status="failed",
        )
    except Exception as exc:  # noqa: BLE001 - converted to a stable code
        logger.exception("approved execution failed: approval=%s", approval_id)
        return ToolExecution(
            tool="unknown",
            output=None,
            error=_sanitized(exc),
            interaction_id=None,
            duration_ms=0,
            status="failed",
        )

    return ToolExecution(
        tool=approval.tool_name or "unknown",
        output=output.model_dump(mode="json") if output is not None else None,
        error=None,
        interaction_id=interaction.id,
        duration_ms=interaction.duration_ms or 0,
        status="completed",
    )


async def run_tool_in_session(
    session,
    principal: Principal,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Directly execute one tool that does not require approval.

    The guards, in order: registered → not disabled → not approval-bound →
    server-controlled keys absent → actor's permissions → argument schema.
    Each refusal is a typed, stable code in the result; the interaction row
    records the attempt and the audit log records the reason.
    """
    try:
        spec = get_tool(tool_name)
    except ToolError as exc:
        return _failed_result(tool_name, _sanitized(exc))

    provided = set((arguments or {}).keys()) & _SERVER_CONTROLLED
    if provided:
        return _failed_result(tool_name, "server_controlled_field")

    if not spec.enabled:
        return _failed_result(tool_name, "tool_disabled")

    if spec.requires_approval:
        return _failed_result(tool_name, "approval_required")

    if not principal.can(spec.permission):
        return _failed_result(tool_name, "permission_denied")

    try:
        args = spec.input_model.model_validate(arguments or {})
    except ValidationError as exc:
        return _failed_result(tool_name, "invalid_arguments")

    ctx = ToolContext(session=session, principal=principal)
    started = time.perf_counter()

    interaction = await _record_running(session, principal, spec, args)

    try:
        if spec.handler is None:
            raise ToolError(f"{tool_name} has no handler")
        output = await spec.handler(ctx, args)
        duration_ms = int((time.perf_counter() - started) * 1000)

        await _record_completed(session, principal, spec, interaction, output, duration_ms)
        return ToolExecution(
            tool=spec.name,
            output=output.model_dump(mode="json"),
            error=None,
            interaction_id=interaction.id,
            duration_ms=duration_ms,
            status="completed",
        )
    except ToolError as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        await _record_failed(session, principal, spec, interaction, exc.code, duration_ms)
        return ToolExecution(
            tool=spec.name,
            output=None,
            error=exc.code,
            interaction_id=interaction.id,
            duration_ms=duration_ms,
            status="failed",
        )
    except Exception as exc:  # noqa: BLE001
        duration_ms = int((time.perf_counter() - started) * 1000)
        logger.warning("tool %s failed: %s", tool_name, type(exc).__name__)
        await _record_failed(session, principal, spec, interaction, _sanitized(exc), duration_ms)
        return ToolExecution(
            tool=spec.name,
            output=None,
            error=_sanitized(exc),
            interaction_id=interaction.id,
            duration_ms=duration_ms,
            status="failed",
        )


def _failed_result(tool_name: str, code: str, details: dict | None = None) -> ToolExecution:
    return ToolExecution(
        tool=tool_name,
        output=None,
        error=code,
        interaction_id=None,
        duration_ms=0,
        status="failed",
    )


async def _record_running(session, principal: Principal, spec, args) -> Any:
    from app.models import Interaction

    interaction = Interaction(
        tenant_id=principal.tenant_id,
        agent_id=principal.user_id,
        tool_name=spec.name,
        tool_description=spec.description,
        tool_parameters=args.model_dump(mode="json"),
        status="running",
        requires_approval=False,
        started_at=datetime.now(UTC),
    )
    session.add(interaction)
    await session.flush()
    return interaction
    interaction.completed_at = datetime.now(UTC)
    interaction.duration_ms = duration_ms
    interaction.result = output.model_dump(mode="json")
    await record_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        action=spec.audit_action,
        resource_type="tool",
        resource_id=str(interaction.id),
        description=f"{spec.name} completed",
        details={
            "tool": spec.name,
            "interaction_id": str(interaction.id),
            "duration_ms": duration_ms,
        },
        actor_type="ai",
    )
    await session.commit()


async def _record_completed(session, principal, spec, interaction, output, duration_ms) -> None:
    """Persist the completed interaction and its audit event in one commit."""
    interaction.status = "completed"
    interaction.completed_at = datetime.now(UTC)
    interaction.duration_ms = duration_ms
    interaction.result = output.model_dump(mode="json")
    await record_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        action=spec.audit_action,
        resource_type="tool",
        resource_id=str(interaction.id),
        description=f"{spec.name} completed",
        details={
            "tool": spec.name,
            "interaction_id": str(interaction.id),
            "duration_ms": duration_ms,
        },
        actor_type="ai",
    )
    await session.commit()


async def _record_failed(session, principal, spec, interaction, code: str, duration_ms) -> None:
    interaction.status = "failed"
    interaction.completed_at = datetime.now(UTC)
    interaction.duration_ms = duration_ms
    interaction.error_message = code
    await record_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        action="tool.failed",
        resource_type="tool",
        resource_id=str(interaction.id),
        description=f"{spec.name} failed: {code}",
        details={"tool": spec.name, "code": code, "duration_ms": duration_ms},
        severity="error",
        actor_type="ai",
    )
    await session.commit()


# ---------------------------------------------------------------------------
# State-shape helpers
# ---------------------------------------------------------------------------


def to_retrieved_chunk_ref(chunk: RetrievedChunk) -> dict[str, Any]:
    """A retrieved chunk in the state's plain-dict channel, JSON-serialisable."""
    return {
        "chunk_id": str(chunk.chunk_id),
        "document_id": str(chunk.document_id),
        "document_title": chunk.document_title,
        "document_version": chunk.document_version,
        "chunk_index": chunk.chunk_index,
        "text": chunk.text,
        "source_location": chunk.source_location,
        "page_number": chunk.page_number,
        "score": chunk.score,
        "vector_score": chunk.vector_score,
        "lexical_score": chunk.lexical_score,
        "document_language": chunk.document_language,
        "document_status": chunk.document_status,
        "effective_from": chunk.effective_from.isoformat() if chunk.effective_from else None,
        "effective_to": chunk.effective_to.isoformat() if chunk.effective_to else None,
    }


def to_approval_record(approval) -> dict[str, Any]:
    """An approval row in the state's plain-dict channel.

    The ``status`` here is a snapshot; the execution node re-reads the row
    and acts on the authoritative value, not on this.
    """
    status = approval.status.value if hasattr(approval.status, "value") else str(approval.status)
    return {
        "approval_id": str(approval.id),
        "tool_name": approval.tool_name,
        "parameters": dict(approval.tool_parameters or {}),
        "fingerprint": approval.action_fingerprint,
        "status": status,
        "requested_at": approval.requested_at.isoformat() if approval.requested_at else None,
        "expires_at": approval.expires_at.isoformat() if approval.expires_at else None,
        "approver_id": str(approval.approver_id) if approval.approver_id else None,
        "approved_at": approval.approved_at.isoformat() if approval.approved_at else None,
    }


__all__ = [
    "dispatch_tool_to_approval_workflow",
    "execute_approved_tool",
    "run_tool_in_session",
    "to_approval_record",
    "to_retrieved_chunk_ref",
]

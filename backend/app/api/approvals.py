"""Approval workflow endpoints.

An approval is the only path by which a sensitive tool action is authorised.
The approver is always the authenticated caller, never a request parameter, and
a requester may not approve their own request. Both decisions are audited.
"""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Principal, require
from app.core.permissions import Permission
from app.db import get_session
from app.db.tenant_context import commit_and_refresh
from app.models import Approval
from app.models.audit_event import AuditEventSeverity, AuditEventType
from app.schemas import (
    ApprovalActionCreate,
    ApprovalCreate,
    ApprovalDecision,
    ApprovalExecutionRead,
    ApprovalRead,
)
from app.services import approvals as approval_service
from app.services.approvals import (
    ApprovalAlreadyExecutedError,
    ApprovalError,
    ApprovalExpiredError,
    ApprovalNotApprovedError,
    ApprovalNotFoundError,
    ApprovalNotRequiredError,
    ApprovalPayloadChangedError,
    ApprovalRequesterMismatchError,
    ApprovalSelfApprovalError,
)
from app.services.audit import record_event
from app.services.temporal import as_utc
from app.services.tool_registry import ToolError, UnknownToolError

approvals_router = APIRouter(prefix="/approvals")

_NOT_FOUND = HTTPException(
    status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found"
)

_APPROVAL_ERROR_STATUS: dict[type[ApprovalError], int] = {
    ApprovalNotFoundError: status.HTTP_404_NOT_FOUND,
    ApprovalNotApprovedError: status.HTTP_409_CONFLICT,
    ApprovalExpiredError: status.HTTP_409_CONFLICT,
    ApprovalAlreadyExecutedError: status.HTTP_409_CONFLICT,
    ApprovalPayloadChangedError: status.HTTP_409_CONFLICT,
    ApprovalRequesterMismatchError: status.HTTP_403_FORBIDDEN,
    ApprovalSelfApprovalError: status.HTTP_403_FORBIDDEN,
    ApprovalNotRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


async def _get_owned(
    session: AsyncSession, approval_id: uuid.UUID, tenant_id: uuid.UUID
) -> Approval:
    row = (
        await session.execute(
            select(Approval).where(Approval.id == approval_id, Approval.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise _NOT_FOUND
    return row


def _require_pending(approval: Approval) -> None:
    if approval.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Approval request is not pending (status: {approval.status})",
        )


@approvals_router.get("", response_model=list[ApprovalRead])
async def list_approvals(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    status_filter: str | None = Query(None, alias="status", max_length=20),
    priority: str | None = Query(None, max_length=20),
    requester_id: uuid.UUID | None = Query(None),
    principal: Principal = Depends(require(Permission.APPROVAL_READ)),
    session: AsyncSession = Depends(get_session),
) -> list[Approval]:
    """List approval requests in the caller's tenant."""
    query = select(Approval).where(Approval.tenant_id == principal.tenant_id)
    if status_filter:
        query = query.where(Approval.status == status_filter)
    if priority:
        query = query.where(Approval.priority == priority)
    if requester_id:
        query = query.where(Approval.requester_id == requester_id)
    query = query.order_by(Approval.requested_at.desc()).offset(skip).limit(limit)
    return list((await session.execute(query)).scalars())


@approvals_router.get("/{approval_id}", response_model=ApprovalRead)
async def get_approval(
    approval_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.APPROVAL_READ)),
    session: AsyncSession = Depends(get_session),
) -> Approval:
    """Get one approval request in the caller's tenant."""
    return await _get_owned(session, approval_id, principal.tenant_id)


@approvals_router.post("", response_model=ApprovalRead, status_code=status.HTTP_201_CREATED)
async def create_approval(
    payload: ApprovalCreate,
    principal: Principal = Depends(require(Permission.TOOL_EXECUTE)),
    session: AsyncSession = Depends(get_session),
) -> Approval:
    """Raise an approval request on behalf of the authenticated caller."""
    approval = Approval(
        tenant_id=principal.tenant_id,
        requester_id=principal.user_id,
        action_type=payload.action_type,
        action_description=payload.action_description,
        action_details=payload.action_details,
        priority=payload.priority,
        expires_in_seconds=payload.expires_in_seconds,
        expires_at=(
            datetime.now(UTC) + timedelta(seconds=payload.expires_in_seconds)
            if payload.expires_in_seconds
            else None
        ),
        status="pending",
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
        description=f"Approval requested for {payload.action_type}",
        details={"action_type": payload.action_type, "priority": payload.priority},
        category=AuditEventType.USER_ACTION,
    )

    await commit_and_refresh(session, approval, approval.tenant_id)
    return approval


async def _decide(
    *,
    approval_id: uuid.UUID,
    decision: ApprovalDecision,
    principal: Principal,
    session: AsyncSession,
) -> Approval:
    approval = await _get_owned(session, approval_id, principal.tenant_id)
    _require_pending(approval)

    now = datetime.now(UTC)
    if approval.expires_at is not None and now >= as_utc(approval.expires_at):
        approval.status = "expired"
        approval.expired_at = now
        await record_event(
            session,
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            action="approval.expired",
            resource_type="approval",
            resource_id=str(approval.id),
            description=f"{approval.action_type} expired before a decision",
            details={"expires_at": approval.expires_at.isoformat()},
            category=AuditEventType.SECURITY,
            severity=AuditEventSeverity.WARNING,
        )
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Approval request has expired"
        )

    if approval.requester_id == principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A requester cannot decide their own approval request",
        )

    approved = decision.decision.value == "approve"
    approval.status = "approved" if approved else "rejected"
    approval.approver_id = principal.user_id
    approval.approved_at = datetime.now(UTC)
    approval.approver_notes = decision.notes

    await record_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        action="approval.approved" if approved else "approval.rejected",
        resource_type="approval",
        resource_id=str(approval.id),
        description=(f"{approval.action_type} {'approved' if approved else 'rejected'}"),
        details={
            "requester_id": str(approval.requester_id),
            "approver_id": str(principal.user_id),
            "notes": decision.notes,
        },
        category=AuditEventType.SECURITY,
        severity=AuditEventSeverity.WARNING,
    )

    await commit_and_refresh(session, approval, approval.tenant_id)
    return approval


@approvals_router.post("/{approval_id}/decision", response_model=ApprovalRead)
async def decide_approval(
    approval_id: uuid.UUID,
    decision: ApprovalDecision,
    principal: Principal = Depends(require(Permission.APPROVAL_DECIDE)),
    session: AsyncSession = Depends(get_session),
) -> Approval:
    """Approve or reject a pending request as the authenticated supervisor."""
    return await _decide(
        approval_id=approval_id,
        decision=decision,
        principal=principal,
        session=session,
    )


@approvals_router.delete("/{approval_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_approval(
    approval_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.APPROVAL_READ)),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Cancel a pending request. Only its requester may withdraw it."""
    approval = await _get_owned(session, approval_id, principal.tenant_id)
    _require_pending(approval)
    if approval.requester_id != principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the requester may cancel this request",
        )
    approval.status = "cancelled"
    await record_event(
        session,
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        action="approval.cancelled",
        resource_type="approval",
        resource_id=str(approval.id),
        description=f"{approval.action_type} cancelled by requester",
        category=AuditEventType.USER_ACTION,
    )
    await session.commit()


def _approval_http_error(exc: ApprovalError) -> HTTPException:
    code = _APPROVAL_ERROR_STATUS.get(type(exc), status.HTTP_409_CONFLICT)
    return HTTPException(status_code=code, detail={"code": exc.code, "message": exc.message})


@approvals_router.post("/action", response_model=ApprovalRead, status_code=status.HTTP_201_CREATED)
async def request_action(
    payload: ApprovalActionCreate,
    principal: Principal = Depends(require(Permission.TOOL_EXECUTE)),
    session: AsyncSession = Depends(get_session),
) -> Approval:
    """Raise an approval bound to one tool and one payload.

    The payload is validated against the tool's input schema here, so the
    approval cannot be granted for arguments the dispatcher would reject.
    """
    try:
        return await approval_service.request_action_approval(
            session,
            principal,
            tool_name=payload.tool_name,
            parameters=payload.parameters,
            description=payload.description,
            priority=payload.priority,
            ttl_seconds=payload.ttl_seconds,
        )
    except UnknownToolError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except ToolError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except ApprovalError as exc:
        raise _approval_http_error(exc) from exc


@approvals_router.post("/{approval_id}/execute", response_model=ApprovalExecutionRead)
async def execute_approval(
    approval_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.TOOL_EXECUTE)),
    session: AsyncSession = Depends(get_session),
) -> ApprovalExecutionRead:
    """Execute the action an approval authorises, exactly once.

    The payload is read from the approval row, never from this request. A
    denied, expired, already-executed or re-bound approval never reaches a
    handler.
    """
    try:
        approval, interaction, _ = await approval_service.execute_approved(
            session, principal, approval_id=approval_id
        )
    except ApprovalError as exc:
        raise _approval_http_error(exc) from exc
    except ToolError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": exc.code, "message": exc.message},
        ) from exc

    return ApprovalExecutionRead(
        approval_id=approval.id,
        tool_name=approval.tool_name or "",
        interaction_id=interaction.id,
        executed_at=approval.executed_at or datetime.now(UTC),
        before=approval.before_state,
        after=approval.after_state,
    )

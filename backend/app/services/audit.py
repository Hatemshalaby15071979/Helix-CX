"""Audit event writer.

Every state change that matters for accountability goes through here. The
writer adds the row to the caller's session and does not commit, so the audit
record and the change it describes commit or roll back together.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_event import AuditEvent, AuditEventSeverity, AuditEventType


async def record_event(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    action: str,
    resource_type: str,
    description: str,
    resource_id: str | None = None,
    details: dict[str, Any] | None = None,
    category: str = AuditEventType.DATA,
    severity: str = AuditEventSeverity.INFO,
    actor_type: str = "user",
    ip_address: str | None = None,
    conversation_id: uuid.UUID | None = None,
) -> AuditEvent:
    """Stage an audit event. The caller owns the transaction."""
    event = AuditEvent(
        tenant_id=tenant_id,
        actor_id=actor_id,
        actor_type=actor_type,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        description=description,
        details=details or {},
        category=category,
        severity=severity,
        ip_address=ip_address,
        conversation_id=conversation_id,
    )
    session.add(event)
    return event

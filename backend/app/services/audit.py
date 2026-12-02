"""Audit event writer.

Every state change that matters for accountability goes through here. The
writer adds the row to the caller's session and does not commit, so the audit
record and the change it describes commit or roll back together.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_event import AuditEvent, AuditEventSeverity, AuditEventType

# G18: audit details are for accountability, not content. These keys may hold
# raw message/transcript/audio text, tool payloads or credentials, so they are
# removed at any depth before the row is written. Callers keep the authoritative
# copy on their own row (e.g. Approval.before_state); audit keeps ids/counts.
_REDACTED_DETAIL_KEYS = frozenset(
    {
        "access_token",
        "after",
        "api_key",
        "argument",
        "arguments",
        "audio",
        "authorization",
        "before",
        "content",
        "error",
        "excerpt",
        "message",
        "password",
        "password_hash",
        "refresh_token",
        "secret",
        "text",
        "token",
        "transcript",
    }
)


def _sanitize_details(value: Any) -> Any:
    """Recursively drop content-bearing keys from an audit details payload."""
    if isinstance(value, dict):
        return {
            key: _sanitize_details(item)
            for key, item in value.items()
            if str(key).lower() not in _REDACTED_DETAIL_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize_details(item) for item in value]
    return value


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
        details=_sanitize_details(details or {}),
        category=category,
        severity=severity,
        ip_address=ip_address,
        conversation_id=conversation_id,
    )
    session.add(event)
    return event

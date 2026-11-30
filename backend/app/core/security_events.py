"""Structured security-event logging.

Emits JSON security events via ``app.core.logging``. Sensitive values are
redacted by the formatter; callers must not pass raw passwords, tokens, secrets,
or unnecessary PII. Request correlation id, timestamp, severity, actor/tenant
(opaque ids only) are attached.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.logging import sanitize

# Consistent event identifiers (dot-namespaced).
AUTH_SUCCESS = "auth.success"
AUTH_FAILURE = "auth.failure"
ACCOUNT_LOCKOUT = "account.lockout"
TOKEN_REVOKED = "token.revoked"
REFRESH_TOKEN_REUSE = "refresh_token.reuse"
AUTHORIZATION_FAILURE = "authorization.failure"
CROSS_TENANT_ACCESS_ATTEMPT = "cross_tenant.access_attempt"
ADMIN_SECURITY_ACTION = "admin.security_action"
RATE_LIMIT_VIOLATION = "rate_limit.violation"

# AI pipeline controls (Phase 3G).
AI_PROMPT_INJECTION = "ai.prompt_injection"
AI_EVIDENCE_QUARANTINE = "ai.evidence_quarantine"
AI_UNSAFE_OUTPUT = "ai.unsafe_output"
AI_CITATION_VIOLATION = "ai.citation_violation"
AI_NUMERIC_GROUNDING_VIOLATION = "ai.numeric_grounding_violation"

SEV_INFO = "info"
SEV_WARNING = "warning"
SEV_ERROR = "error"
SEV_CRITICAL = "critical"

_log = logging.getLogger("app.security")

# Map event -> default severity
_DEFAULT_SEVERITY = {
    AUTH_SUCCESS: SEV_INFO,
    AUTH_FAILURE: SEV_WARNING,
    ACCOUNT_LOCKOUT: SEV_WARNING,
    TOKEN_REVOKED: SEV_INFO,
    REFRESH_TOKEN_REUSE: SEV_CRITICAL,
    AUTHORIZATION_FAILURE: SEV_WARNING,
    CROSS_TENANT_ACCESS_ATTEMPT: SEV_CRITICAL,
    ADMIN_SECURITY_ACTION: SEV_WARNING,
    RATE_LIMIT_VIOLATION: SEV_WARNING,
    AI_PROMPT_INJECTION: SEV_WARNING,
    AI_EVIDENCE_QUARANTINE: SEV_WARNING,
    AI_UNSAFE_OUTPUT: SEV_WARNING,
    AI_CITATION_VIOLATION: SEV_WARNING,
    AI_NUMERIC_GROUNDING_VIOLATION: SEV_WARNING,
}


def emit_security_event(
    event: str,
    *,
    severity: str | None = None,
    request_id: str | None = None,
    actor_id: str | None = None,
    tenant_id: str | None = None,
    ip_address: str | None = None,
    outcome: str | None = None,
    **fields: Any,
) -> None:
    """Emit a sanitized structured security event."""
    sev = severity or _DEFAULT_SEVERITY.get(event, SEV_INFO)
    clean = sanitize(fields)
    extra_fields = {k: v for k, v in clean.items() if v is not None}
    level = (
        logging.INFO
        if sev == SEV_INFO
        else (logging.WARNING if sev in (SEV_WARNING,) else logging.ERROR)
    )
    _log.log(
        level,
        event,
        extra={
            "event": event,
            "severity": sev,
            "category": "security",
            "request_id": request_id,
            "actor_id": actor_id,
            "tenant_id": tenant_id,
            "ip_address": ip_address,
            "outcome": outcome,
            "extra_fields": extra_fields,
        },
    )

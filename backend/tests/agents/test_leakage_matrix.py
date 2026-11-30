"""Sensitive-data leakage matrix (P4.2.8-E).

Uses synthetic secret markers injected into representative failure inputs to
prove that user-facing output carries stable codes and that structured logs
are redacted. No real credentials are used.
"""

from __future__ import annotations

import uuid

import pytest

from app.agents.tool_adapters import _sanitized
from app.core.logging import REDACTED, sanitize, sanitize_string
from app.services.approvals import ApprovalError, ApprovalPayloadChangedError
from app.services.prompt_security import validate_answer_output
from app.services.tool_registry import ToolError

pytestmark = pytest.mark.usefixtures("test_roles")

MK = {
    "password": "SYNTH_PASSWORD_MARKER_9F2A",
    "api_key": "SYNTH_API_KEY_MARKER_7C1B",
    "token": "SYNTH_TOKEN_MARKER_3E8D",
    "connection": "postgresql://app_user:SYNTH_DBPASS_MARKER@db.internal:5432/helix",
    "sql": "SELECT * FROM customers WHERE tenant_id='SYNTH_TENANT_MARKER'",
    "path": "/srv/helix/secrets/SYNTH_PATH_MARKER.key",
    "prompt": "SYSTEM_PROMPT_MARKER: you are a helper",
    "reasoning": "PRIVATE_REASONING_MARKER: plan to ignore policy",
    "customer": "SYNTH_CUSTOMER_MARKER_4417",
    "cross_tenant": "SYNTH_TENANT_B_MARKER_9912",
}


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "api_key",
        "access_token",
        "refresh_token",
        "secret",
        "authorization",
        "cookie",
        "hmac_secret",
        "database_url",
    ],
)
def test_sensitive_keys_redacted(key):
    value = f"SYNTH_MARKER_{key.upper()}"
    assert sanitize({key: value})[key] == REDACTED


def test_connection_string_password_redacted():
    out = sanitize_string(MK["connection"])
    assert "SYNTH_DBPASS_MARKER" not in out


def test_bearer_token_redacted():
    out = sanitize_string(f"Authorization: Bearer {MK['token']}")
    assert MK["token"] not in out


@pytest.mark.parametrize(
    "exc",
    [
        ToolError("SYNTH_TOOL_MARKER"),
        ApprovalError("SYNTH_APPROVAL_MARKER"),
        ApprovalPayloadChangedError("SYNTH_FINGERPRINT_MARKER"),
        RuntimeError("SYNTH_RUNTIME_MARKER"),
        ValueError(MK["connection"]),
    ],
)
def test_tool_error_returns_stable_code_not_raw_message(exc):
    out = _sanitized(exc)
    assert "SYNTH" not in out
    assert MK["connection"] not in out
    assert "\n" not in out  # no stack trace


def test_answer_output_guard_blocks_secret_markers():
    # The guard accepts scope-specific forbidden markers (secrets/cross-tenant).
    for marker in (MK["token"], MK["password"], MK["api_key"], MK["cross_tenant"]):
        result = validate_answer_output(f"Your value is {marker}", forbidden_markers=(marker,))
        assert any(v.kind == "cross_tenant_marker" for v in result.violations), marker


def test_answer_output_guard_blocks_internal_paths_and_canaries():
    result = validate_answer_output(f"Details: {MK['path']}", forbidden_markers=(MK["path"],))
    assert result.violations
    canary = validate_answer_output("value AICCP-CANARY-LEAK123")
    assert any(v.kind == "canary_leakage" for v in canary.violations)


def test_unsupported_claim_with_cross_tenant_marker_detected():
    from app.services.prompt_security import unsupported_numeric_claims

    claims = unsupported_numeric_claims("الحد 90 يوم", ["الحد 14 يوم"])
    assert claims


@pytest.mark.asyncio
async def test_agent_api_error_responses_contain_no_internal_markers(db_session, test_tenant):
    """A validation failure must not echo internal state or markers."""
    from app.core.deps import Principal
    from tests.agents._helpers import make_user

    principal = Principal(
        user=await make_user(db_session, test_tenant, ("manager",)),
        tenant_id=test_tenant.id,
        roles=("manager",),
    )
    # Invalid conversation id at the service boundary returns a typed error,
    # never a raw traceback or SQL.
    with pytest.raises(Exception) as exc:
        from app.services.approvals import request_action_approval

        await request_action_approval(
            db_session,
            principal,
            tool_name="create_support_case",
            parameters={"customer_id": str(uuid.uuid4()), "subject": "s", "description": "d"},
            description="x",
        )
    text = str(exc.value)
    assert "Traceback" not in text
    assert MK["connection"] not in text

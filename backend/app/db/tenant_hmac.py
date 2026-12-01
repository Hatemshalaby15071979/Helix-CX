"""HMAC-authenticated tenant context tokens.

The tenant identity used by PostgreSQL RLS is derived from the authenticated
``Principal`` and minted here as an HMAC-SHA256 token. The secret is shared with
the database SECURITY DEFINER verifier (provisioned by the P4 tenant-identity
migration). The token is NOT an authorization decision by itself: it binds a
trusted tenant id to PostgreSQL so the verifier can distinguish a context set
by the application from one forged by arbitrary SQL under the runtime role.

Threat model (see docs/PHASE_4_2_TENANT_IDENTITY_ADR.md): a caller with only SQL
execution under the runtime role can set ``app.tenant_id`` to any value but
cannot mint a matching ``app.tenant_token`` because it cannot read the secret
or call a signing function. The verifier therefore returns NULL for forged
context and RLS fails closed.
"""

from __future__ import annotations

import hashlib
import hmac

from app.core.config import DEV_TENANT_CONTEXT_HMAC_SECRET_HEX, settings


def tenant_hmac_secret() -> bytes:
    """Return the HMAC key bytes, from config or the documented dev default."""
    value = settings.TENANT_CONTEXT_HMAC_SECRET.strip()
    if not value:
        value = DEV_TENANT_CONTEXT_HMAC_SECRET_HEX
    try:
        key = bytes.fromhex(value)
    except ValueError as exc:
        raise RuntimeError("TENANT_CONTEXT_HMAC_SECRET must be hex-encoded") from exc
    if len(key) < 32:
        raise RuntimeError("TENANT_CONTEXT_HMAC_SECRET must be at least 32 bytes")
    return key


def mint_tenant_token(tenant_id: str) -> str:
    """Mint a hex HMAC-SHA256 token binding the trusted tenant id."""
    return hmac.new(tenant_hmac_secret(), tenant_id.encode("utf-8"), hashlib.sha256).hexdigest()


def mint_tenant_token_with(tenant_id: str, secret_hex: str) -> str:
    """Mint a token with an explicitly supplied hex key (validation use only)."""
    return hmac.new(
        bytes.fromhex(secret_hex), tenant_id.encode("utf-8"), hashlib.sha256
    ).hexdigest()

"""G15: refuse to install or retain the public dev tenant-HMAC secret.

Revision ``f4d2a1e6b3c8`` falls back to a public development HMAC key when
``TENANT_CONTEXT_HMAC_SECRET`` is unset. That fallback is safe for development
only: the key is published in the repository, so a database holding it lets
anyone mint a valid ``app.tenant_token`` and defeat RLS tenant isolation.

This revision does not change schema. It refuses to run when a production-like
deployment would install or keep that key, and tells the operator how to fix it.
Tests may opt into the dev key with the explicitly named
``HELIX_ALLOW_DEV_TENANT_SECRET=1`` hatch, which is rejected in production.
"""

from __future__ import annotations

import hashlib
import os
import re

from sqlalchemy import text

from alembic import op

# Derived, not copied: keeps the public dev key out of the migration literal.
DEV_TENANT_CONTEXT_HMAC_SECRET_HEX = hashlib.sha256(b"helix-cx-dev-tenant-context-key").hexdigest()

revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels: str | None = None
depends_on: str | None = None

HATCH_VAR = "HELIX_ALLOW_DEV_TENANT_SECRET"
PLACEHOLDER_MARKERS = ("change_me", "change-me", "changeme")
GUIDANCE = (
    "set TENANT_CONTEXT_HMAC_SECRET to a fresh hex key generated with "
    "`openssl rand -hex 32` (64 hex chars, >=32 bytes); if this database was "
    "ever migrated without the variable, rotate it with "
    "`scripts/rotate_tenant_secret.sh` and treat the old key as compromised"
)


def _is_production() -> bool:
    return os.environ.get("ENVIRONMENT", "").strip().lower() == "production"


def _hatch_active() -> bool:
    return os.environ.get(HATCH_VAR, "").strip() == "1"


def _validate_hex(value: str) -> bytes:
    if not re.fullmatch(r"[0-9a-fA-F]{64,}", value):
        raise ValueError(
            f"TENANT_CONTEXT_HMAC_SECRET must be at least 64 hex characters (32 bytes). {GUIDANCE}"
        )
    if any(marker in value.lower() for marker in PLACEHOLDER_MARKERS):
        raise ValueError(f"TENANT_CONTEXT_HMAC_SECRET is a placeholder. {GUIDANCE}")
    return bytes.fromhex(value)


def _resolve_secret() -> str:
    """Return the hex secret this migration permits, or raise with guidance."""
    raw = os.environ.get("TENANT_CONTEXT_HMAC_SECRET", "").strip()
    if _is_production() and _hatch_active():
        raise RuntimeError(f"{HATCH_VAR}=1 is rejected when ENVIRONMENT=production. {GUIDANCE}")
    if not raw or raw.lower() == DEV_TENANT_CONTEXT_HMAC_SECRET_HEX.lower():
        if _hatch_active():
            return DEV_TENANT_CONTEXT_HMAC_SECRET_HEX
        raise RuntimeError(
            "refusing to install the public dev tenant HMAC secret: "
            f"TENANT_CONTEXT_HMAC_SECRET is unset or equals the dev constant. {GUIDANCE}"
        )
    _validate_hex(raw)
    return raw


def _stored_hex(conn) -> str | None:
    row = conn.execute(
        text("SELECT encode(secret, 'hex') FROM app.tenant_auth_secret WHERE id = 1")
    ).fetchone()
    return row[0] if row else None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    if _hatch_active() and not _is_production():
        print(
            "[migration] TEST-ONLY HATCH ACTIVE: dev tenant-secret handling is "
            f"permitted because {HATCH_VAR}=1; never use this in production"
        )

    secret_hex = _resolve_secret()
    stored = _stored_hex(op.get_bind())
    if stored is None:
        raise RuntimeError(
            "app.tenant_auth_secret has no row with id=1; rerun the HMAC migration chain. "
            + GUIDANCE
        )
    if stored.lower() == DEV_TENANT_CONTEXT_HMAC_SECRET_HEX.lower():
        raise RuntimeError(
            "refusing to continue: this database stores the public dev tenant HMAC "
            f"secret in app.tenant_auth_secret. {GUIDANCE}"
        )
    if stored.lower() != secret_hex.lower():
        raise RuntimeError(
            "the stored tenant HMAC secret does not match TENANT_CONTEXT_HMAC_SECRET; "
            "re-run the rotation procedure before upgrading. " + GUIDANCE
        )


def downgrade() -> None:
    """No schema change was made; downgrade is a no-op."""

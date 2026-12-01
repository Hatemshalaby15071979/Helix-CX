"""Rotate the tenant HMAC secret stored in app.tenant_auth_secret (G15).

Run only with an admin/migrator DSN. Never prints secret material.
"""

from __future__ import annotations

import os
import re
import sys

import psycopg

from app.core.config import DEV_TENANT_CONTEXT_HMAC_SECRET_HEX

PLACEHOLDER_MARKERS = ("change_me", "change-me", "changeme")
GUIDANCE = "generate a replacement with `openssl rand -hex 32`"


def _psycopg_url(url: str) -> str:
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql://", 1)
    if url.startswith("postgresql+psycopg://"):
        return url.replace("postgresql+psycopg://", "postgresql://", 1)
    if url.startswith("postgresql://"):
        return url
    raise ValueError("DATABASE_URL must be a PostgreSQL DSN")


def main() -> int:
    dsn = _psycopg_url(os.environ.get("DATABASE_URL", "").strip())
    new_hex = os.environ.get("TENANT_CONTEXT_HMAC_SECRET", "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{64,}", new_hex):
        print(
            f"ERROR: TENANT_CONTEXT_HMAC_SECRET must be >=64 hex chars; {GUIDANCE}", file=sys.stderr
        )
        return 2
    if any(m in new_hex.lower() for m in PLACEHOLDER_MARKERS):
        print(f"ERROR: TENANT_CONTEXT_HMAC_SECRET is a placeholder; {GUIDANCE}", file=sys.stderr)
        return 2
    if new_hex.lower() == DEV_TENANT_CONTEXT_HMAC_SECRET_HEX:
        print(f"ERROR: refusing to install the public dev key; {GUIDANCE}", file=sys.stderr)
        return 2

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT encode(secret, 'hex') FROM app.tenant_auth_secret WHERE id=1")
            row = cur.fetchone()
            if row is None:
                print(
                    "ERROR: app.tenant_auth_secret has no id=1 row; run migrations first",
                    file=sys.stderr,
                )
                return 2
            old_hex = row[0]
            old_state = (
                "public dev key"
                if old_hex.lower() == DEV_TENANT_CONTEXT_HMAC_SECRET_HEX
                else "a previously configured key"
            )
            cur.execute(
                "UPDATE app.tenant_auth_secret SET secret = decode(%s, 'hex') WHERE id=1",
                (new_hex,),
            )
            cur.execute("SELECT encode(secret, 'hex') FROM app.tenant_auth_secret WHERE id=1")
            assert cur.fetchone()[0].lower() == new_hex.lower()

    print(f"tenant HMAC secret rotated (previous value: {old_state}); secret value not printed")
    print("Existing app.tenant_token values minted under the old key no longer verify;")
    print("re-establish tenant sessions/requests so the application re-mints tokens.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Startup validation for the HMAC-authenticated tenant-context boundary.

Verifies, using the *actual runtime credentials*, that:

* ``app.current_tenant_id()`` is a SECURITY DEFINER function owned by the
  migration/admin role (not the runtime role),
* the runtime role cannot read the verification secret table,
* a token minted by this application is accepted for its tenant,
* a forged/mismatched token is rejected (fails closed).

Production startup refuses to proceed if any check fails. This turns the ADR's
prototype into an enforced runtime guarantee.
"""

from __future__ import annotations

import uuid

import psycopg
from psycopg.rows import dict_row

from app.db.tenant_hmac import (
    DEV_TENANT_CONTEXT_HMAC_SECRET_HEX,
    mint_tenant_token,
    mint_tenant_token_with,
)


def _psycopg_url(sqlalchemy_url: str) -> str:
    url = sqlalchemy_url.strip()
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql://", 1)
    if url.startswith("postgresql://"):
        return url
    raise ValueError(f"Not a psycopg-compatible URL: {url!r}")


async def validate_tenant_context_mechanism(database_url: str) -> dict[str, bool]:
    """Return per-check results; all must be True for a safe deployment."""
    dsn = _psycopg_url(database_url)
    probe_tenant = str(uuid.uuid4())
    good_token = mint_tenant_token(probe_tenant)
    results: dict[str, bool] = {}

    async with await psycopg.AsyncConnection.connect(
        dsn, autocommit=True, row_factory=dict_row
    ) as conn:
        # Function ownership / SECURITY DEFINER / search path.
        fn = await (
            await conn.execute(
                """
                SELECT p.prosecdef AS secdef,
                       pg_get_userbyid(p.proowner) AS owner,
                       p.proconfig AS proconfig
                FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'app' AND p.proname = 'current_tenant_id'
                """
            )
        ).fetchone()
        results["verifier_exists"] = fn is not None
        results["verifier_is_security_definer"] = bool(fn and fn["secdef"])
        results["verifier_owner_is_admin"] = bool(fn and fn["owner"] == "postgres")
        results["verifier_has_locked_search_path"] = bool(
            fn and fn["proconfig"] and any("search_path" in c for c in fn["proconfig"])
        )

        # Secret table exists and is not readable by current (runtime) role.
        # pg_class (public-readable) rather than information_schema, which
        # hides objects the runtime role has no privileges on.
        secret = await (
            await conn.execute(
                """
                SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname='app' AND c.relname='tenant_auth_secret' AND c.relkind='r'
                """
            )
        ).fetchone()
        results["secret_table_exists"] = secret is not None
        try:
            await conn.execute("SELECT secret FROM app.tenant_auth_secret WHERE id=1")
            results["secret_not_readable_by_runtime"] = False
        except psycopg.errors.InsufficientPrivilege:
            results["secret_not_readable_by_runtime"] = True
        except Exception:
            results["secret_not_readable_by_runtime"] = False

        # Good token minted by this app is accepted for its tenant.
        await conn.execute("SELECT set_config('app.tenant_id', %s, false)", (probe_tenant,))
        await conn.execute("SELECT set_config('app.tenant_token', %s, false)", (good_token,))
        row = await (await conn.execute("SELECT app.current_tenant_id() AS tid")).fetchone()
        results["valid_token_accepted"] = bool(row and str(row["tid"]) == probe_tenant)

        # Forged token (valid form, wrong value) is rejected -> NULL.
        await conn.execute("SELECT set_config('app.tenant_token', %s, false)", ("0" * 64,))
        row = await (await conn.execute("SELECT app.current_tenant_id() AS tid")).fetchone()
        results["forged_token_rejected"] = bool(row and row["tid"] is None)

        # Mismatched tenant id with the good token is rejected.
        await conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(uuid.uuid4()),))
        await conn.execute("SELECT set_config('app.tenant_token', %s, false)", (good_token,))
        row = await (await conn.execute("SELECT app.current_tenant_id() AS tid")).fetchone()
        results["tenant_token_mismatch_rejected"] = bool(row and row["tid"] is None)

        # G15: a token minted with the PUBLIC dev key must not verify. The
        # runtime role cannot read the secret table, so this is a positive probe
        # through the SECURITY DEFINER verifier, not a privileged table read.
        await conn.execute("SELECT set_config('app.tenant_id', %s, false)", (probe_tenant,))
        await conn.execute(
            "SELECT set_config('app.tenant_token', %s, false)",
            (mint_tenant_token_with(probe_tenant, DEV_TENANT_CONTEXT_HMAC_SECRET_HEX),),
        )
        row = await (await conn.execute("SELECT app.current_tenant_id() AS tid")).fetchone()
        results["public_dev_secret_not_accepted"] = bool(row and row["tid"] is None)

    return results


def assert_tenant_context_safe(results: dict[str, bool]) -> None:
    failed = [name for name, ok in results.items() if not ok]
    if failed:
        if "public_dev_secret_not_accepted" in failed:
            raise RuntimeError(
                "HMAC tenant-context validation failed: the public development tenant "
                "secret is in use in app.tenant_auth_secret. Generate a fresh key with "
                "`openssl rand -hex 32`, rotate it with scripts/rotate_tenant_secret.sh, "
                "and re-establish tenant sessions (old tokens will stop verifying)."
            )
        raise RuntimeError(f"HMAC tenant-context validation failed: {failed}")

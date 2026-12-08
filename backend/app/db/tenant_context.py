"""Tenant context injection for PostgreSQL Row-Level Security.

Sets the session-level ``app.tenant_id`` GUC (generalized update command)
parameter on every database session so that RLS policies can enforce per-tenant
isolation at the storage engine. The setting is transaction-local
(``set_config(..., True)``) and is reset on every session boundary — it never
survives a connection-pool reuse.

Design constraints:
  * Never trust a client-supplied tenant identifier for this value. It is derived
    from the authenticated principal and set only by the application server.
  * The third argument to ``set_config`` is ``True``, meaning "local only" — the
    value is NOT persisted to ``postgresql.conf`` and does NOT survive beyond the
    current transaction/session.
  * Failed transactions and rolled-back sessions still reset the context because
    the finally block always runs.
  * If the tenant ID is missing (e.g. an internal query outside the request path),
    the context is left unset rather than injecting a stale value.
  * This module must never be called with an invalid UUID string; validation
    happens at the call site in ``app.core.deps.get_current_principal``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection
    from sqlalchemy.orm import Session
    from sqlalchemy.orm.session import SessionTransaction


async def set_tenant_context(session: AsyncSession, tenant_id: str) -> None:
    """Set the ``app.tenant_id`` GUC for the duration of this transaction.

    Uses ``set_config(name, value, is_local=True)`` so the setting:
      - applies only to the current session/connection, not globally,
      - is automatically cleared when the transaction ends,
      - cannot leak between pooled connections because every request re-sets it.

    Parameters
    ----------
    session : AsyncSession
        The SQLAlchemy async session currently bound to a PostgreSQL connection.
    tenant_id : str
        The UUID string of the authenticated caller's tenant. Must be a valid
        uuid4 output; invalid values surface as a database error which is
        intentionally left unhandled — it signals a programming bug, not a user
        error.

    Note
    ----
    This is a no-op on non-PostgreSQL dialects (e.g. sqlite+aiosqlite used by
    the test suite). The actual isolation boundary on those backends is the
    existing application-level ``tenant_id`` filter that callers apply explicitly.
    """
    from sqlalchemy import text

    # Detect the bound dialect early; skip silently on SQLite/test backends
    # rather than raising "no such function: set_config".
    try:
        dialect_name = session.bind.dialect.name  # type: ignore[union-attr]
    except AttributeError:
        dialect_name = "unknown"
    if dialect_name != "postgresql":
        return

    from app.db.tenant_hmac import mint_tenant_token

    # Set BOTH the tenant id and its HMAC-authenticated token in the same
    # transaction. PostgreSQL's SECURITY DEFINER verifier rejects a tenant id
    # without a matching token, so arbitrary SQL cannot forge tenant context.
    await session.execute(
        text("SELECT set_config('app.tenant_id', :tid, true)"),
        {"tid": tenant_id},
    )
    await session.execute(
        text("SELECT set_config('app.tenant_token', :tok, true)"),
        {"tok": mint_tenant_token(tenant_id)},
    )
    # Remember the verified tenant on the session itself. set_config(...,
    # is_local=True) dies at COMMIT, and several services commit mid-request
    # (ingestion stage transitions, answer pipeline, auth counters); without
    # this, the next statement in the same session runs with no tenant
    # context and RLS correctly - but unusably - hides the caller's own rows
    # (R14-B/N19: ingestion UPDATE matched 0 rows). The Session
    # "after_begin" listener below re-applies the context at the next
    # transaction begin (gated on a preceding commit — see there).
    try:
        session.info["helix_tenant_id"] = tenant_id
    except Exception:  # noqa: BLE001 - fake/minimal sessions in unit tests
        pass


def _restore_tenant_context_on_begin(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    """Session 'after_begin' listener: re-apply the stashed tenant context.

    Runs in the sync Session greenlet (safe for sync cursor execution).
    Only ever restores a tenant id previously set through
    :func:`set_tenant_context` (i.e. derived from the verified principal),
    and mints its token the same way — forged SQL cannot seed `session.info`
    from outside the application session object.
    """
    # Only restore after a COMMIT (flag set by _mark_restore_on_commit).
    # After a rollback the context must stay cleared — transaction-local
    # semantics preserved (a rolled-back unit of work re-establishes its
    # own context explicitly, as get_current_principal does per request).
    if not session.info.pop("helix_restore_after_commit", False):
        return
    tenant_id = session.info.get("helix_tenant_id")
    if not tenant_id:
        return
    try:
        dialect_name = session.bind.dialect.name  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001 - no bind yet; nothing to restore on
        return
    if dialect_name != "postgresql":
        return
    from sqlalchemy import text as _text

    from app.db.tenant_hmac import mint_tenant_token

    conn = connection
    conn.execute(
        _text("SELECT set_config('app.tenant_id', :tid, true)"),
        {"tid": str(tenant_id)},
    )
    conn.execute(
        _text("SELECT set_config('app.tenant_token', :tok, true)"),
        {"tok": mint_tenant_token(str(tenant_id))},
    )


_registered = False


def _mark_restore_on_commit(session: Session) -> None:
    """After a successful commit, the next transaction on this session
    should re-apply the stashed tenant context (mid-request commits in
    ingestion/answers/auth lose the transaction-local GUC)."""
    if session.info.get("helix_tenant_id"):
        session.info["helix_restore_after_commit"] = True


def _clear_stashed_context(session: Session) -> None:
    """After a rollback, drop the stash: no context resurrection."""
    try:
        session.info.pop("helix_tenant_id", None)
        session.info.pop("helix_restore_after_commit", None)
    except Exception:  # noqa: BLE001 - fake/minimal sessions in unit tests
        pass
    session.info.pop("helix_restore_after_commit", None)


def _ensure_begin_listener() -> None:
    global _registered
    if _registered:
        return
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    event.listen(Session, "after_begin", _restore_tenant_context_on_begin)
    event.listen(Session, "after_commit", _mark_restore_on_commit)
    event.listen(Session, "after_rollback", _clear_stashed_context)
    _registered = True


async def reset_tenant_context(session: AsyncSession) -> None:
    """Clear the ``app.tenant_id`` GUC to prevent cross-request leakage.

    Call this in the ``finally`` block of ``get_session()`` so that if a
    connection is returned to the pool without an explicit clear, the next
    request will overwrite it via ``set_tenant_context`` anyway. This function
    exists for defensive completeness and for any background-job path that may
    hold a session across multiple logical operations.
    """
    from sqlalchemy import text

    try:
        session.info.pop("helix_tenant_id", None)
        session.info.pop("helix_restore_after_commit", None)
    except Exception:  # noqa: BLE001 - fake/minimal sessions in unit tests
        pass
    try:
        await session.execute(text("SELECT set_config('app.tenant_id', NULL, true)"))
        await session.execute(text("SELECT set_config('app.tenant_token', NULL, true)"))
    except Exception as exc:  # noqa: BLE001 — best-effort cleanup; do not crash shutdown
        logger.debug("Failed to reset tenant context on session close: %s", exc)


async def commit_and_refresh(session: AsyncSession, obj: object, tenant_id: object) -> None:
    """Flush + refresh **before** commit; roll back on any failure.

    R14-B/N20a+N19: ``commit(); refresh()`` under `helix_runtime` loses the
    transaction-local tenant context at commit, so the refresh sees zero
    rows, raises, and the request 500s *after* the row persisted. Refreshing
    inside the transaction makes failures happen pre-commit (rollback leaves
    nothing behind); re-applying the tenant context after commit keeps later
    attribute access in the same request under RLS.
    """
    try:
        await session.flush()
        await session.refresh(obj)  # type: ignore[arg-type]
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    await set_tenant_context(session, str(tenant_id))


_ensure_begin_listener()

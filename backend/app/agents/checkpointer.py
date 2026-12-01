"""Managed lifecycle for the PostgreSQL checkpoint saver.

The compiled graph's checkpointer owns a psycopg pool, not a single
connection: a request that finishes must not close the pool out from under
other in-flight executions. The pool lives for the *application* lifespan,
is created once, is set up (migrations) once at startup, and is closed once
at shutdown — never per request, and never after the graph has compiled.

The pool must be opened on the event loop the graph runs on, so
``AsyncCheckpointManager`` is an application-lifetime object the FastAPI
lifespan creates and tears down; the graph builder only borrows its pool.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import settings

_checkpoint_tenant_id: ContextVar[str | None] = ContextVar("checkpoint_tenant_id", default=None)


def set_checkpoint_tenant(tenant_id: str | None):
    return _checkpoint_tenant_id.set(str(tenant_id) if tenant_id is not None else None)


def reset_checkpoint_tenant(token) -> None:
    _checkpoint_tenant_id.reset(token)


def _psycopg_url(sqlalchemy_url: str) -> str:
    """Translate the application's SQLAlchemy URL to a psycopg connection URL.

    The application uses ``postgresql+asyncpg``; psycopg speaks
    ``postgresql://``. Anything else is a misconfiguration and fails fast at
    startup rather than on the first checkpoint write.
    """
    url = sqlalchemy_url.strip()
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql://", 1)
    if url.startswith("postgresql://"):
        return url
    raise ValueError(
        f"DATABASE_URL {url!r} is not a usable psycopg connection URL "
        "(expected postgresql:// or postgresql+asyncpg://)"
    )


@dataclass
class AsyncCheckpointManager:
    """Owns the pool and the checkpointer for the application lifetime."""

    pool: AsyncConnectionPool
    checkpointer: AsyncPostgresSaver


async def _configure_checkpoint_connection(conn) -> None:
    """Set authenticated tenant context on every pool checkout.

    Mints the HMAC token from the trusted tenant id (ContextVar) and sets both
    ``app.tenant_id`` and ``app.tenant_token`` so the database SECURITY DEFINER
    verifier can authenticate it. ``app.current_tenant_id`` is also set for
    *transitional compatibility* with not-yet-migrated databases; once every
    environment has the P4 HMAC migration the legacy GUC is ignored by policy
    and this line can be removed (see ADR migration stage / expiry).
    """
    from app.db.tenant_hmac import mint_tenant_token

    tenant_id = _checkpoint_tenant_id.get()
    if tenant_id:
        token = mint_tenant_token(tenant_id)
        await conn.execute("SELECT set_config('app.tenant_id', %s, false)", (tenant_id,))
        await conn.execute("SELECT set_config('app.tenant_token', %s, false)", (token,))
        await conn.execute("SELECT set_config('app.current_tenant_id', %s, false)", (tenant_id,))
    else:
        await conn.execute("SELECT set_config('app.tenant_id', '', false)")
        await conn.execute("SELECT set_config('app.tenant_token', '', false)")
        await conn.execute("SELECT set_config('app.current_tenant_id', '', false)")


def _new_pool(connection_url: str, *, min_size: int, max_size: int) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        conninfo=connection_url,
        min_size=min_size,
        max_size=max_size,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        configure=_configure_checkpoint_connection,
        check=_configure_checkpoint_connection,
    )


async def validate_runtime_role(connection_url: str) -> dict[str, bool | str]:
    """Inspect the DB role used by connection_url; production should be
    non-superuser/NOBYPASSRLS."""
    import psycopg
    from psycopg.rows import dict_row

    dsn = _psycopg_url(connection_url)
    async with await psycopg.AsyncConnection.connect(
        dsn, autocommit=True, row_factory=dict_row
    ) as conn:
        row = await (
            await conn.execute(
                "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
            )
        ).fetchone()
    return dict(row or {})


CHECKPOINT_TABLES = (
    "checkpoints",
    "checkpoint_writes",
    "checkpoint_blobs",
    "checkpoint_migrations",
)


async def _assert_checkpoint_schema(pool) -> None:
    """Fail fast when the migrated checkpoint schema is absent.

    Production DDL belongs to Alembic: the runtime role is deliberately not
    granted CREATE on `public`, so ``checkpointer.setup()`` cannot run there.
    """
    async with pool.connection() as conn:
        columns = ", ".join(f"to_regclass('{table}') AS {table}" for table in CHECKPOINT_TABLES)
        result = await conn.execute(f"SELECT {columns}")
        row = await result.fetchone()
    # The pool uses dict_row; without explicit aliases every column would be
    # named "to_regclass" and collapse into a single dictionary entry.
    if row is None:
        missing = list(CHECKPOINT_TABLES)
    else:
        missing = [name for name, oid in row.items() if oid is None]
    if missing:
        raise RuntimeError(
            f"checkpoint tables missing: {', '.join(missing)}; run 'alembic upgrade head'"
        )


async def create_checkpoint_manager(
    database_url: str | None = None,
    *,
    min_size: int = 2,
    max_size: int = 10,
    strict_runtime_role: bool = False,
    run_setup: bool = True,
) -> AsyncCheckpointManager:
    """Create, open and prepare a checkpoint pool + saver. Call at startup.

    With ``run_setup=True`` (dev/test), ``checkpointer.setup()`` creates the
    checkpoint tables. Production passes ``False``: Alembic owns the schema
    and the non-superuser runtime role has no CREATE privilege, so setup would
    fail even though the tables already exist. The migrated tables are
    verified explicitly instead.
    """
    url = _psycopg_url(database_url or settings.DATABASE_URL)
    if strict_runtime_role:
        info = await validate_runtime_role(url)
        if info.get("rolsuper") or info.get("rolbypassrls"):
            raise RuntimeError(f"checkpoint runtime role is unsafe: {info}")
    pool = _new_pool(url, min_size=min_size, max_size=max_size)
    await pool.open()
    checkpointer = AsyncPostgresSaver(pool)
    if run_setup:
        await checkpointer.setup()
    else:
        await _assert_checkpoint_schema(pool)
    return AsyncCheckpointManager(pool=pool, checkpointer=checkpointer)


async def close_checkpoint_manager(manager: AsyncCheckpointManager) -> None:
    """Tear down at application shutdown, after every execution has drained."""
    await manager.pool.close()


_manager: AsyncCheckpointManager | None = None


def set_checkpoint_manager(manager: AsyncCheckpointManager | None) -> None:
    """Register the application-level manager (called from the FastAPI lifespan)."""
    global _manager
    _manager = manager


def get_checkpoint_manager() -> AsyncCheckpointManager:
    """The application-level manager, or a clear error when there is none."""
    if _manager is None:
        raise RuntimeError(
            "no checkpoint manager registered; start one with create_checkpoint_manager() "
            "during the application lifespan"
        )
    return _manager


def get_checkpointer() -> AsyncPostgresSaver:
    """The shared checkpointer behind the application pool."""
    return get_checkpoint_manager().checkpointer


class TenantScopedCheckpointSaver(BaseCheckpointSaver):
    """Application-boundary tenant isolation for LangGraph checkpoint access.

    LangGraph checkpoint tables are shared storage without native Helix RLS.
    This wrapper enforces that every checkpoint operation uses a thread_id that
    belongs to the trusted tenant and sets the DB tenant GUC for RLS-compatible
    policies. It is a defense-in-depth control; DB-level RLS should also be
    applied where compatible.
    """

    def __init__(self, inner, tenant_id: str):
        super().__init__(serde=getattr(inner, "serde", None))
        self.inner = inner
        self.tenant_id = str(tenant_id)
        self._prefix = f"agent-{self.tenant_id}-"

    def _validate_config(self, config):
        cfg = (config or {}).get("configurable") or {}
        thread_id = str(cfg.get("thread_id") or "")
        if not thread_id.startswith(self._prefix):
            raise PermissionError("checkpoint tenant boundary violation")
        return config

    @contextmanager
    def _tenant_scope(self):
        token = set_checkpoint_tenant(self.tenant_id)
        try:
            yield
        finally:
            reset_checkpoint_tenant(token)

    def get_tuple(self, config):
        with self._tenant_scope():
            return self.inner.get_tuple(self._validate_config(config))

    def list(self, config, *, filter=None, before=None, limit=None):
        with self._tenant_scope():
            return self.inner.list(
                self._validate_config(config), filter=filter, before=before, limit=limit
            )

    def put(self, config, checkpoint, metadata, new_versions):
        with self._tenant_scope():
            return self.inner.put(self._validate_config(config), checkpoint, metadata, new_versions)

    def put_writes(self, config, writes, task_id, task_path=""):
        with self._tenant_scope():
            return self.inner.put_writes(
                self._validate_config(config), writes, task_id, task_path=task_path
            )

    async def aget_tuple(self, config):
        with self._tenant_scope():
            return await self.inner.aget_tuple(self._validate_config(config))

    async def alist(self, config, *, filter=None, before=None, limit=None):
        with self._tenant_scope():
            async for item in self.inner.alist(
                self._validate_config(config), filter=filter, before=before, limit=limit
            ):
                yield item

    async def aput(self, config, checkpoint, metadata, new_versions):
        with self._tenant_scope():
            return await self.inner.aput(
                self._validate_config(config), checkpoint, metadata, new_versions
            )

    async def aput_writes(self, config, writes, task_id, task_path=""):
        with self._tenant_scope():
            return await self.inner.aput_writes(
                self._validate_config(config), writes, task_id, task_path=task_path
            )

    def get_next_version(self, current, channel):
        return self.inner.get_next_version(current, channel)


__all__ = [
    "AsyncCheckpointManager",
    "TenantScopedCheckpointSaver",
    "close_checkpoint_manager",
    "create_checkpoint_manager",
    "get_checkpointer",
    "get_checkpoint_manager",
    "set_checkpoint_manager",
]

"""Database initialization and session management."""

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import settings

# A connection is bound to the event loop that created it, so a pool may only
# hand it back to that same loop. Production runs one long-lived loop and keeps
# the pool; everywhere else (tests, short-lived workers) a fresh loop would
# receive a connection bound to a dead loop and raise asyncpg "Future attached
# to a different loop". NullPool closes each connection on return, so no
# connection can cross loops. This is the actual fix, not a suppression.
_engine_kwargs: dict[str, object] = {"echo": settings.DEBUG, "pool_pre_ping": True}
if not settings.is_production:
    _engine_kwargs["poolclass"] = NullPool

# Create async engine
engine: AsyncEngine = create_async_engine(settings.DATABASE_URL, **_engine_kwargs)

# Create session maker
AsyncSessionLocal = sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# Create base class for models
Base = declarative_base()


async def get_session() -> AsyncSession:
    """Dependency function for getting database session.

    Resets any stale ``app.tenant_id`` GUC inherited from a pooled connection
    so that a subsequent request's context (or lack thereof) is always fresh.
    The actual tenant ID is set later in ``app.core.deps.get_current_principal``
    after the bearer token has been verified and the caller's tenant resolved.
    """
    from app.db.tenant_context import reset_tenant_context

    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await reset_tenant_context(session)
            await session.close()


async def close_db() -> None:
    """Dispose of the connection pool on shutdown."""
    await engine.dispose()

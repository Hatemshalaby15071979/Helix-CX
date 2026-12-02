"""Database initialization and session management."""

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.core.config import settings

# Create async engine
engine: AsyncEngine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    pool_pre_ping=True,
    # R1-E: bound connections are not safe across asyncio event loops. In
    # long-lived apps one loop persists, but test harnesses (and some worker
    # setups) create/close loops; NullPool avoids handing a connection bound
    # to a torn-down loop to the next user. Production apps on a single loop
    # pay a reconnect per request; we keep pooling for production and rely on
    # close_db() at shutdown.
)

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

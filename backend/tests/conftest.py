"""Test configuration and fixtures for Arabic ECC Backend."""

import os
import sys
import uuid
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db import Base
from app.models import Role, Tenant, User, UserRole
from app.services import throttling as throttling_module

# R13-G: the runtime-role integration suite needs a migrated database and a
# least-privilege login. It is collected only when HELIX_RUNTIME_INTEGRATION is
# set (its own CI job); the superuser suite neither runs it nor pays a skip.
collect_ignore: list[str] = []
if os.environ.get("HELIX_RUNTIME_INTEGRATION", "").lower() not in {"1", "true", "yes"}:
    collect_ignore.append("test_runtime_role_integration.py")
    # R14-B: the OpenAPI write-endpoint sweep needs the runtime-role login;
    # it runs only in the runtime-role CI job, never as a skip elsewhere.
    collect_ignore.append("test_runtime_write_endpoints.py")

# Test database URL - use sqlite in-memory for faster tests
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")

# Captured before the autouse fakeredis fixture patches it. The redis_live
# fixture restores this real factory so marked tests exercise a live Redis.
_REAL_REDIS_FACTORY = throttling_module._get_redis_client
_REDIS_URL_ENV_VARS = ("REDIS_URL_TEST", "REDIS_URL")
# Agreed CI ceiling: the no-services baseline is 84 skips (825 passed).
# CI sets MAX_TEST_SKIPS explicitly; this local default only bounds runaway skips.
_MAX_TEST_SKIPS = int(os.environ.get("MAX_TEST_SKIPS", "89"))
_skipped_nodeids: set[str] = set()
_skipped_redis_live: list[str] = []
_redis_live_nodeids: set[str] = set()


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "redis_live: requires a reachable real Redis (REDIS_URL_TEST or REDIS_URL)",
    )


def pytest_collection_modifyitems(items):
    _redis_live_nodeids.clear()
    for item in items:
        if "redis_live" in item.keywords:
            _redis_live_nodeids.add(item.nodeid)


def pytest_runtest_logreport(report):
    if report.skipped and report.when in {"setup", "call"}:
        _skipped_nodeids.add(report.nodeid)
        if report.nodeid in _redis_live_nodeids:
            _skipped_redis_live.append(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if os.environ.get("CI", "").lower() == "true" and _skipped_redis_live:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        if reporter:
            reporter.write_line(
                f"CI GUARD: {len(_skipped_redis_live)} redis_live test(s) skipped; "
                "a real Redis service is required in CI"
            )
    if len(_skipped_nodeids) > _MAX_TEST_SKIPS:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        if reporter:
            reporter.write_line(
                f"SKIP GUARD: {len(_skipped_nodeids)} skips exceed MAX_TEST_SKIPS={_MAX_TEST_SKIPS}"
            )


@pytest.fixture(scope="session")
async def redis_live_url():
    """Resolve and probe a real Redis once; skip when absent or unreachable."""
    import redis.asyncio as aioredis

    url = next((os.environ[name] for name in _REDIS_URL_ENV_VARS if os.environ.get(name)), None)
    if not url:
        pytest.skip("real Redis not configured: set REDIS_URL_TEST or REDIS_URL")
    client = aioredis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
    try:
        await client.ping()
    except Exception as exc:
        pytest.skip(f"real Redis unreachable at configured URL: {type(exc).__name__}")
    finally:
        await client.aclose()
    return url


@pytest.fixture(autouse=True)
def _apply_redis_live_marker(request, override_redis_for_tests):
    """Apply the live-Redis fixture to every test marked ``redis_live``."""
    if "redis_live" in request.keywords:
        # Depends on override_redis_for_tests so the real factory patch wins.
        request.getfixturevalue("redis_live")


@pytest.fixture
async def redis_live(redis_live_url, monkeypatch):
    """Point the application at live Redis and isolate its keys per test."""
    import redis.asyncio as aioredis

    from app.core.config import settings

    monkeypatch.setattr(settings, "REDIS_URL", redis_live_url)
    monkeypatch.setattr(throttling_module, "_get_redis_client", _REAL_REDIS_FACTORY)
    client = aioredis.from_url(redis_live_url, decode_responses=True)
    await client.flushdb()
    try:
        yield redis_live_url
    finally:
        await client.flushdb()
        await client.aclose()


@pytest.fixture
def fakeredis_client():
    """Provide a fakeredis client for testing.

    Uses fakeredis.aioredis.FakeRedis which mimics redis.asyncio.Redis interface.
    Function-scoped to ensure test isolation.
    """
    import fakeredis.aioredis

    return fakeredis.aioredis.FakeRedis(decode_responses=True)


@pytest.fixture(autouse=True)
async def _clear_fakeredis(fakeredis_client):
    """Clear fakeredis between tests to ensure isolation."""
    yield
    await fakeredis_client.flushall()


@pytest.fixture(autouse=True)
def override_redis_for_tests(fakeredis_client, monkeypatch):
    """Override Redis client creation to use fakeredis in tests.

    This fixture automatically applies to all tests, ensuring no real Redis
    connection is attempted. The throttling module's _get_redis_client()
    is patched to return the fakeredis client.
    """
    import app.services.throttling as throttling_module

    # Patch the _get_redis_client function to return our fakeredis client
    original_get_redis = throttling_module._get_redis_client

    def patched_get_redis():
        return fakeredis_client

    monkeypatch.setattr(throttling_module, "_get_redis_client", patched_get_redis)

    # Also patch settings to use fail_open policy for tests (so Redis errors don't block)
    import app.core.config as config_module

    original_policy = config_module.settings.THROTTLE_REDIS_FAILURE_POLICY
    monkeypatch.setattr(config_module.settings, "THROTTLE_REDIS_FAILURE_POLICY", "fail_open")

    # Set a test secret for HMAC
    monkeypatch.setattr(
        config_module.settings, "THROTTLE_ACCOUNT_KEY_SECRET", "test-secret-for-hmac"
    )

    yield

    # Restore
    monkeypatch.setattr(throttling_module, "_get_redis_client", original_get_redis)
    monkeypatch.setattr(config_module.settings, "THROTTLE_REDIS_FAILURE_POLICY", original_policy)


def _assert_destructive_test_database_allowed(url: str) -> None:
    """Refuse to run the destructive session fixture on a non-throwaway DB.

    ``async_engine`` runs ``Base.metadata.create_all`` and, at session end,
    ``drop_all`` against ``TEST_DATABASE_URL``. Pointing it at a pilot or
    production database would drop real tables. The database name must end in
    ``_test``, or the operator must set ``HELIX_ALLOW_DESTRUCTIVE_TEST_DB=1``
    and the name must still contain ``test``. In-memory SQLite is inherently
    throwaway and is allowed.
    """
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database in {None, "", ":memory:"}:
        return
    name = parsed.database or ""
    opt_in = os.environ.get("HELIX_ALLOW_DESTRUCTIVE_TEST_DB", "").lower() in {
        "1",
        "true",
        "yes",
    }
    if name.endswith("_test") or (opt_in and "test" in name.lower()):
        return
    raise RuntimeError(
        "refusing to run the destructive pytest session fixture: database "
        f"{name!r} is not a throwaway test database. Use a name ending in "
        "'_test', or set HELIX_ALLOW_DESTRUCTIVE_TEST_DB=1 and keep 'test' in "
        "the name. The fixture runs create_all/drop_all and would destroy data."
    )


@pytest_asyncio.fixture(scope="session")
async def async_engine():
    """Create async database engine for testing."""
    _assert_destructive_test_database_allowed(TEST_DATABASE_URL)
    engine = create_async_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False} if "sqlite" in TEST_DATABASE_URL else {},
        poolclass=StaticPool,
    )

    # Create tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    # Drop tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(async_engine) -> AsyncGenerator[AsyncSession, None]:
    """Create a database session for each test."""
    async_session_factory = async_sessionmaker(
        async_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with async_session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def test_user_for_auth(db_session: AsyncSession, test_tenant: Tenant, test_roles: dict):
    """Create a test user with role for auth testing - returns dict-like with email attr."""
    user = User(
        email=f"test-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Test User",
        password_hash="hashed_password_here",  # Placeholder - will be mocked in tests
        tenant_id=test_tenant.id,
        is_active=True,
        is_verified=True,
    )
    db_session.add(user)
    await db_session.commit()

    # Assign role through the mapped association so audit columns are set.
    admin_role = test_roles.get("admin")
    if admin_role:
        db_session.add(UserRole(user_id=user.id, role_id=admin_role.id))
    await db_session.commit()

    # Refresh user to load roles relationship
    await db_session.refresh(user)

    # Create a simple object that has email attribute for test compatibility
    class UserForAuth:
        def __init__(self, user_obj):
            self.id = user_obj.id
            self.email = user_obj.email

    return UserForAuth(user)


@pytest.fixture
def tenant_data():
    """Sample tenant data for testing."""
    return {
        "name": "Test Organization",
        "domain": "test.example.com",
        "email": "admin@test.example.com",
        "is_active": True,
        "settings": {"test_mode": True},
    }


@pytest_asyncio.fixture
async def test_tenant(db_session: AsyncSession):
    """Create a test tenant."""
    tenant = Tenant(
        name="Test Tenant",
        domain=f"test-{uuid.uuid4().hex[:8]}@example.com",
        email=f"admin-{uuid.uuid4().hex[:8]}@test.example.com",
        is_active=True,
        settings={"test_mode": True},
    )
    db_session.add(tenant)
    await db_session.commit()
    return tenant


@pytest_asyncio.fixture
async def test_roles(db_session: AsyncSession):
    """Create default roles for testing - uses merge for idempotency."""
    roles = {}
    for role_name, role_info in Role.ROLES.items():
        # Query for existing role first
        result = await db_session.execute(select(Role).where(Role.name == role_name))
        existing_role = result.scalar_one_or_none()
        if existing_role:
            roles[role_name] = existing_role
        else:
            role = Role(
                name=role_name,
                description=role_info["description"],
                is_system_role=True,
                hierarchy=role_info["hierarchy"],
                is_active=True,
            )
            db_session.add(role)
            roles[role_name] = role

    await db_session.commit()
    return roles


@pytest_asyncio.fixture
async def test_user(db_session: AsyncSession, test_tenant: Tenant, test_roles: dict):
    """Create a test user with role."""
    from app.core.security import get_password_hash

    user = User(
        email=f"test-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Test User",
        password_hash=get_password_hash("password"),
        tenant_id=test_tenant.id,
        is_active=True,
        is_verified=True,
    )
    db_session.add(user)
    await db_session.commit()

    # Assign role through the mapped association so audit columns are set.
    admin_role = test_roles.get("admin")
    if admin_role:
        db_session.add(UserRole(user_id=user.id, role_id=admin_role.id))
    await db_session.commit()

    # Refresh user to load roles relationship
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def test_customer(db_session: AsyncSession, test_tenant: Tenant):
    """Create a test customer."""
    from app.models import Customer

    customer = Customer(
        tenant_id=test_tenant.id,
        name="Test Customer",
        email=f"customer-{uuid.uuid4().hex[:8]}@test.com",
        phone=f"+1{uuid.uuid4().hex[:10]}",
        customer_type="individual",
        is_active=True,
    )
    db_session.add(customer)
    await db_session.commit()
    return customer


@pytest_asyncio.fixture
async def test_document(db_session: AsyncSession, test_tenant: Tenant):
    """Create a test document."""
    from app.models import Document

    document = Document(
        tenant_id=test_tenant.id,
        title=f"Test Document {uuid.uuid4().hex[:8]}",
        title_ar="وثيقة اختبار",
        content="This is test content for the document.",
        content_ar="هذا هو المحتوى للوثيقة.",
        language="ar",
    )
    db_session.add(document)
    await db_session.commit()
    return document


@pytest.fixture
def mock_ollama_client():
    """Create a mock Ollama client."""
    client = MagicMock()
    client.generate = AsyncMock(return_value={"response": "Mocked response"})
    client.list_models = AsyncMock(return_value={"models": [{"name": "llama3.1:latest"}]})
    return client


@pytest.fixture
def mock_http_client():
    """Create a mock HTTP client."""
    client = MagicMock()
    client.get = AsyncMock()
    client.post = AsyncMock()
    client.close = AsyncMock()
    return client

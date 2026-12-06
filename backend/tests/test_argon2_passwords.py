"""G8: Argon2id password hashes with legacy bcrypt verification and upgrade."""

import uuid

import bcrypt
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import (
    ARGON2_PREFIX,
    MAX_LEGACY_PASSWORD_BYTES,
    get_password_hash,
    needs_rehash,
    verify_password,
)
from app.models import Tenant, User
from app.services.authentication import AuthenticationError, authenticate_user


def _legacy_hash(password: str) -> str:
    """A bcrypt row exactly as older releases wrote it."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=5)).decode("ascii")


async def _add_user(session: AsyncSession, tenant: Tenant, password_hash: str) -> User:
    user = User(
        email=f"g8-{uuid.uuid4().hex}@example.com",
        full_name="G8 Test User",
        password_hash=password_hash,
        tenant_id=tenant.id,
        is_active=True,
        is_verified=True,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


def test_new_hash_is_argon2id_with_owasp_params():
    digest = get_password_hash("correct horse battery staple")
    assert digest.startswith(ARGON2_PREFIX)
    # m and p stay at the OWASP minimum; t=6 clears the E3 50 ms target (N11).
    assert digest.split("$")[3] == "m=19456,t=6,p=1"
    assert len(digest) <= 255  # users.password_hash is String(255); no migration
    assert verify_password("correct horse battery staple", digest)
    assert not verify_password("wrong", digest)
    assert needs_rehash(digest) is False


def test_legacy_bcrypt_verifies_directly_without_passlib():
    legacy = _legacy_hash("password")
    assert legacy.startswith("$2b$")
    assert verify_password("password", legacy)
    assert not verify_password("bad", legacy)
    assert needs_rehash(legacy) is True
    # passlib accepted Django's $2y$ spelling; verification must keep working.
    assert verify_password("password", "$2y$" + legacy[4:])


def test_unknown_hash_and_bad_input_fail_closed():
    assert verify_password("x", "not-a-hash") is False
    assert verify_password("x", "") is False
    assert verify_password("x", None) is False  # type: ignore[arg-type]
    assert verify_password(None, get_password_hash("x")) is False  # type: ignore[arg-type]


def test_long_password_edge_cases():
    long = "x" * 200
    digest = get_password_hash(long)
    assert verify_password(long, digest)
    assert not verify_password(long + "y", digest)

    # The 72-byte cap is kept only on the legacy path.
    assert MAX_LEGACY_PASSWORD_BYTES == 72
    legacy = _legacy_hash("x" * 72)
    assert verify_password("x" * 72, legacy)
    assert verify_password("x" * 73, legacy) is False


def test_parameter_change_triggers_rehash(monkeypatch):
    digest = get_password_hash("pw")
    assert needs_rehash(digest) is False
    monkeypatch.setattr(settings, "ARGON2_TIME_COST", 3)
    assert needs_rehash(digest) is True
    stronger = get_password_hash("pw")
    assert stronger != digest
    assert verify_password("pw", stronger)
    assert "t=3" in stronger.split("$")[3]


async def test_legacy_login_upgrades_hash(db_session: AsyncSession, test_tenant: Tenant):
    user = await _add_user(db_session, test_tenant, _legacy_hash("password"))
    assert user.password_hash.startswith("$2b$")

    authenticated = await authenticate_user(db_session, email=user.email, password="password")
    assert authenticated.password_hash.startswith(ARGON2_PREFIX)
    assert verify_password("password", authenticated.password_hash)
    assert needs_rehash(authenticated.password_hash) is False


async def test_rehash_disabled_keeps_legacy_hash(
    db_session: AsyncSession, test_tenant: Tenant, monkeypatch
):
    monkeypatch.setattr(settings, "PASSWORD_REHASH_ON_LOGIN", False)
    legacy = _legacy_hash("password")
    user = await _add_user(db_session, test_tenant, legacy)

    authenticated = await authenticate_user(db_session, email=user.email, password="password")
    assert authenticated.password_hash == legacy


async def test_parameter_change_rehashes_on_login(
    db_session: AsyncSession, test_tenant: Tenant, monkeypatch
):
    user = await _add_user(db_session, test_tenant, get_password_hash("password"))
    monkeypatch.setattr(settings, "ARGON2_TIME_COST", 3)

    authenticated = await authenticate_user(db_session, email=user.email, password="password")
    assert authenticated.password_hash.startswith(ARGON2_PREFIX)
    assert "t=3" in authenticated.password_hash.split("$")[3]
    assert verify_password("password", authenticated.password_hash)


async def test_wrong_password_never_rehashes(db_session: AsyncSession, test_tenant: Tenant):
    legacy = _legacy_hash("password")
    user = await _add_user(db_session, test_tenant, legacy)

    with pytest.raises(AuthenticationError):
        await authenticate_user(db_session, email=user.email, password="wrong")
    await db_session.refresh(user)
    assert user.password_hash == legacy


async def test_unknown_user_verifies_argon2_dummy(db_session: AsyncSession, monkeypatch):
    from app.services import authentication

    seen: list[str] = []
    original = authentication.verify_password

    def _spy(password: str, digest: str) -> bool:
        seen.append(digest)
        return original(password, digest)

    monkeypatch.setattr(authentication, "verify_password", _spy)
    with pytest.raises(AuthenticationError):
        await authenticate_user(
            db_session,
            email=f"unknown-{uuid.uuid4().hex}@example.com",
            password="password",
        )
    assert authentication.DUMMY_HASH.startswith(ARGON2_PREFIX)
    assert seen == [authentication.DUMMY_HASH]


async def test_legacy_72_byte_cap_upgrade_on_login(db_session: AsyncSession, test_tenant: Tenant):
    """
    Legacy bcrypt rejects passwords longer than 72 bytes (returns False).
    After a successful login with a <=72 byte password, the hash is upgraded
    to Argon2id which accepts the full password.

    This test demonstrates the behavior change: legacy path rejects >72 bytes,
    upgraded Argon2id path accepts full length.
    """
    # Short password that works with legacy bcrypt (<=72 bytes)
    short_password = "x" * 50
    assert len(short_password.encode("utf-8")) <= MAX_LEGACY_PASSWORD_BYTES

    # Create a legacy bcrypt hash with short password
    legacy_hash = _legacy_hash(short_password)
    assert legacy_hash.startswith("$2b$")

    user = await _add_user(db_session, test_tenant, legacy_hash)

    # Legacy verification works for short password
    from app.core.security import _verify_legacy_bcrypt

    assert _verify_legacy_bcrypt(short_password, legacy_hash) is True
    assert verify_password(short_password, legacy_hash) is True

    # Long password > 72 bytes - legacy path REJECTS (returns False)
    long_password = "x" * 100
    assert len(long_password.encode("utf-8")) > MAX_LEGACY_PASSWORD_BYTES
    assert _verify_legacy_bcrypt(long_password, legacy_hash) is False
    assert verify_password(long_password, legacy_hash) is False

    # Now log in with the SHORT password - this should upgrade to Argon2id
    authenticated = await authenticate_user(db_session, email=user.email, password=short_password)

    # Hash is now Argon2id
    assert authenticated.password_hash.startswith(ARGON2_PREFIX)
    assert needs_rehash(authenticated.password_hash) is False

    # Argon2id verifies the short password still works
    assert verify_password(short_password, authenticated.password_hash) is True

    # Now test: if we had a user with a long password stored as Argon2id,
    # it would verify the FULL password (no 72-byte truncation)
    # Simulate this by creating an Argon2id hash of the long password directly
    from app.core.security import get_password_hash

    long_hash = get_password_hash(long_password)
    assert verify_password(long_password, long_hash) is True
    assert verify_password(long_password + "y", long_hash) is False
    assert verify_password("x" * 72, long_hash) is False
    assert verify_password("x" * 73, long_hash) is False

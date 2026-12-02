"""Security primitives: password hashing and JWT issue/verification.

The token contract is deliberately narrow. Callers cannot inject arbitrary
claims: the only values that end up in a token are the ones this module writes
from an authenticated database row.
"""

import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import bcrypt
import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import Argon2Error
from jwt.exceptions import InvalidTokenError
from pydantic import BaseModel, ValidationError

from app.core.config import settings

# G8: new hashes are always Argon2id. bcrypt is recognised only to verify rows
# written by older releases; the 72-byte cap applies to that legacy path only.
ARGON2_PREFIX = "$argon2id$"
BCRYPT_PREFIXES = ("$2a$", "$2b$", "$2y$")
MAX_LEGACY_PASSWORD_BYTES = 72

SECRET_KEY = settings.SECRET_KEY
ALGORITHM = settings.JWT_ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES = settings.ACCESS_TOKEN_EXPIRE_MINUTES
REFRESH_TOKEN_EXPIRE_DAYS = settings.REFRESH_TOKEN_EXPIRE_DAYS

REQUIRED_CLAIMS = ("exp", "iat", "sub", "jti", "type")

# Verification accepts only the HMAC family. ``none`` and every asymmetric
# algorithm are excluded, which is what blocks the classic "alg" confusion
# attack. ``app.core.config`` already rejects any other JWT_ALGORITHM value;
# this check makes the verifier fail closed even if settings are bypassed.
ALLOWED_ALGORITHMS = ("HS256", "HS384", "HS512")
if ALGORITHM not in ALLOWED_ALGORITHMS:
    raise RuntimeError(f"unsupported JWT algorithm: {ALGORITHM!r}")


class TokenType(StrEnum):
    """The two token kinds this application issues."""

    ACCESS = "access"
    REFRESH = "refresh"


class TokenError(Exception):
    """Raised when a token is missing, malformed, expired or of the wrong kind."""


class TokenPayload(BaseModel):
    """Verified token claims.

    ``sub`` carries the user id and ``tenant_id`` the owning tenant. Both are
    written by this module from a database row, never from request input.
    """

    sub: str
    tenant_id: str
    type: TokenType
    jti: str
    iat: int
    exp: int
    token_version: int = 1
    roles: list[str] = []


def _validate_password_input(password: str) -> None:
    if not password:
        raise ValueError("password must not be empty")


def _argon2_hasher() -> PasswordHasher:
    """Build the hasher from current settings (so parameter changes are seen)."""
    return PasswordHasher(
        time_cost=settings.ARGON2_TIME_COST,
        memory_cost=settings.ARGON2_MEMORY_COST_KIB,
        parallelism=settings.ARGON2_PARALLELISM,
        hash_len=32,
        salt_len=16,
        type=Type.ID,
    )


def _verify_argon2(plain_password: str, hashed_password: str) -> bool:
    try:
        return _argon2_hasher().verify(hashed_password, plain_password)
    except (Argon2Error, ValueError, TypeError):
        return False


def _verify_legacy_bcrypt(plain_password: str, hashed_password: str) -> bool:
    """Verify an old bcrypt row directly, with the old 72-byte behaviour."""
    try:
        raw = plain_password.encode("utf-8")
        if len(raw) > MAX_LEGACY_PASSWORD_BYTES:
            return False
        # passlib accepted Django's $2y$ spelling as bcrypt; bcrypt does not.
        encoded = hashed_password.encode("ascii")
        if encoded.startswith(b"$2y$"):
            encoded = b"$2b$" + encoded[4:]
        return bcrypt.checkpw(raw, encoded)
    except (ValueError, TypeError):
        return False


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against an Argon2id or legacy bcrypt hash.

    Any unknown format or bad input fails closed, so callers cannot learn
    which case occurred from the result.
    """
    if not isinstance(plain_password, str) or not isinstance(hashed_password, str):
        return False
    if hashed_password.startswith(ARGON2_PREFIX):
        return _verify_argon2(plain_password, hashed_password)
    if hashed_password.startswith(BCRYPT_PREFIXES):
        return _verify_legacy_bcrypt(plain_password, hashed_password)
    return False


def get_password_hash(password: str) -> str:
    """Hash a password with Argon2id for storage (never bcrypt)."""
    _validate_password_input(password)
    return _argon2_hasher().hash(password)


def needs_rehash(hashed_password: str) -> bool:
    """True for a legacy bcrypt row or an Argon2id row with old parameters."""
    if hashed_password.startswith(BCRYPT_PREFIXES):
        return True
    if hashed_password.startswith(ARGON2_PREFIX):
        return _argon2_hasher().check_needs_rehash(hashed_password)
    return False


def _issue(
    *,
    token_type: TokenType,
    user_id: uuid.UUID | str,
    tenant_id: uuid.UUID | str,
    token_version: int,
    roles: list[str],
    expires_delta: timedelta,
) -> tuple[str, str, datetime]:
    """Build and sign a token. Returns (encoded, jti, expiry)."""
    now = datetime.now(UTC)
    expires_at = now + expires_delta
    jti = uuid.uuid4().hex
    claims = {
        "sub": str(user_id),
        "tenant_id": str(tenant_id),
        "type": token_type.value,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "token_version": token_version,
        "roles": roles,
    }
    return jwt.encode(claims, SECRET_KEY, algorithm=ALGORITHM), jti, expires_at


def create_access_token(
    *,
    user_id: uuid.UUID | str,
    tenant_id: uuid.UUID | str,
    token_version: int,
    roles: list[str],
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed access token for an already-authenticated user."""
    encoded, _, _ = _issue(
        token_type=TokenType.ACCESS,
        user_id=user_id,
        tenant_id=tenant_id,
        token_version=token_version,
        roles=roles,
        expires_delta=expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    return encoded


def create_refresh_token(
    *,
    user_id: uuid.UUID | str,
    tenant_id: uuid.UUID | str,
    token_version: int,
    expires_delta: timedelta | None = None,
) -> tuple[str, str, datetime]:
    """Create a refresh token. Returns (encoded, jti, expires_at).

    The jti is returned so the caller can persist it and later detect replay.
    """
    return _issue(
        token_type=TokenType.REFRESH,
        user_id=user_id,
        tenant_id=tenant_id,
        token_version=token_version,
        roles=[],
        expires_delta=expires_delta or timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS),
    )


def decode_token(token: str, *, expected_type: TokenType) -> TokenPayload:
    """Verify a token and return its claims.

    Raises :class:`TokenError` for every failure mode; callers translate that
    into a single opaque 401 so an attacker cannot distinguish signature
    failure from expiry from a wrong token kind.
    """
    try:
        raw = jwt.decode(
            token,
            SECRET_KEY,
            algorithms=list(ALLOWED_ALGORITHMS),
            options={"require": list(REQUIRED_CLAIMS)},
        )
    except InvalidTokenError as exc:
        raise TokenError("invalid token") from exc

    try:
        payload = TokenPayload(**raw)
    except ValidationError as exc:
        raise TokenError("malformed token claims") from exc

    if payload.type is not expected_type:
        raise TokenError("wrong token type")
    return payload


def utcnow() -> datetime:
    """Single source of 'now' for token expiry comparisons."""
    return datetime.now(UTC)

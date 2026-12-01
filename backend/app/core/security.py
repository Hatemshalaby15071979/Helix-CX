"""Security primitives: password hashing and JWT issue/verification.

The token contract is deliberately narrow. Callers cannot inject arbitrary
claims: the only values that end up in a token are the ones this module writes
from an authenticated database row.
"""

import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import jwt
from jwt.exceptions import InvalidTokenError
from passlib.context import CryptContext
from pydantic import BaseModel, ValidationError

from app.core.config import settings

# bcrypt only reads the first 72 bytes of a password. Longer inputs are
# rejected rather than silently truncated, because two different passwords
# sharing a 72-byte prefix would otherwise verify against the same hash.
MAX_PASSWORD_BYTES = 72

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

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
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"password exceeds {MAX_PASSWORD_BYTES} bytes")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash, returning False on any error."""
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except (ValueError, TypeError):
        # Unknown hash format or oversized input: treat as a failed login
        # rather than letting the exception reveal which case occurred.
        return False


def get_password_hash(password: str) -> str:
    """Hash a password for storage."""
    _validate_password_input(password)
    return pwd_context.hash(password)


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

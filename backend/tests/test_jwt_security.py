"""Security tests for the PyJWT-based token verifier.

These exercise the primitive directly (no database, no HTTP) so the algorithm
allowlist, required-claim enforcement and error mapping are proven
independently of the routes that call them.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from datetime import timedelta

import jwt
import pytest
from jwt.warnings import InsecureKeyLengthWarning

from app.core import security
from app.core.security import TokenError, TokenType, decode_token

# 41 bytes: comfortably above the 32-byte minimum PyJWT recommends for HS256.
TEST_KEY = "golden-test-secret-key-0123456789abcdef"

# Minted by python-jose 3.5.0 (the library this application used before the
# PyJWT migration) with TEST_KEY and the claims asserted below. Kept verbatim
# so the upgrade is proven backward compatible: tokens already issued before a
# rolling deploy must keep verifying afterwards.
GOLDEN_JOSE_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiIxMTExMTExMS0xMTExLTExMTEtMTExMS0xMTExMTExMTExMTEiLCJ0ZW5hbnRfaWQiOiIyMjIy"
    "MjIyMi0yMjIyLTIyMjItMjIyMi0yMjIyMjIyMjIyMjIiLCJ0eXBlIjoiYWNjZXNzIiwianRpIjoiZ29sZGVu"
    "anRpMDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3IiwiaWF0IjoxNzY3MjI1NjAwLCJleHAiOjQxMDI0NDQ4MDAs"
    "InRva2VuX3ZlcnNpb24iOjEsInJvbGVzIjpbImFkbWluIl19."
    "p5nGML58mGgEPtQbtED-uK84PbyHPVRjroSwaVxSEPc"
)

# Public half of a throwaway RSA key. Used only as the HMAC secret in the
# algorithm-confusion test; it signs nothing and protects nothing.
PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAz+WWu8HQ4sXXUpwyseOz
G8z0mNVaiVQyhufNbWKqZkwvpNJwPtZ1ft0BuB6t6T/JgLb+i9dMXx9yIgUIzUfg
VmZ3b0yMxgGlPtxBzFz2TFZNO+CgT/9k9hPa00ptemSteb+djnrh+lzSd30Cpxuc
diAgI3qsc/tFJef01E+8d8hxt8eN+DqyPJs2z0gGuqxxZ4cLX6DK5pcsAtCdFVYj
vaOnk+gKanoSS0q3lRGMzXVOWXBpNllg82xIrZ1V3xK3KhJ0JtVWR6HQsopTO01V
8GUmqv4C9voMom7heebdd2qg9/+XLZyELDrvutXrJStwqBdCOU7XUJF3O4ltg9nl
KQIDAQAB
-----END PUBLIC KEY-----"""


@pytest.fixture(autouse=True)
def _use_test_key(monkeypatch):
    """Point the verifier at the key the fixtures were minted with."""
    monkeypatch.setattr(security, "SECRET_KEY", TEST_KEY)


def _claims(**overrides) -> dict:
    claims = {
        "sub": "11111111-1111-1111-1111-111111111111",
        "tenant_id": "22222222-2222-2222-2222-222222222222",
        "type": "access",
        "jti": uuid.uuid4().hex,
        "iat": 1767225600,
        "exp": 4102444800,
        "token_version": 1,
        "roles": ["admin"],
    }
    claims.update(overrides)
    return claims


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _forge(header: dict, payload: dict, signature: bytes) -> str:
    """Build a token by hand so the header is not constrained by the encoder."""
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(payload).encode())}"
    return f"{signing_input}.{_b64(signature)}"


def test_golden_python_jose_token_still_verifies():
    """A token minted by the old library must survive the migration."""
    payload = decode_token(GOLDEN_JOSE_TOKEN, expected_type=TokenType.ACCESS)
    assert payload.sub == "11111111-1111-1111-1111-111111111111"
    assert payload.tenant_id == "22222222-2222-2222-2222-222222222222"
    assert payload.jti == "goldenjti0123456789abcdef01234567"
    assert payload.type is TokenType.ACCESS


def test_alg_none_is_rejected():
    """An unsigned token must never be accepted."""
    token = _forge({"alg": "none", "typ": "JWT"}, _claims(), b"")
    with pytest.raises(TokenError):
        decode_token(token, expected_type=TokenType.ACCESS)


def test_rs256_algorithm_confusion_is_rejected():
    """An RS256 header with an HMAC-over-public-key signature is rejected."""
    payload = _claims()
    signing_input = (
        f"{_b64(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode())}."
        f"{_b64(json.dumps(payload).encode())}"
    )
    forged = hmac.new(PUBLIC_KEY_PEM.encode(), signing_input.encode(), hashlib.sha256).digest()
    with pytest.raises(TokenError):
        decode_token(f"{signing_input}.{_b64(forged)}", expected_type=TokenType.ACCESS)


def test_expired_token_is_rejected():
    token = security.create_access_token(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        token_version=1,
        roles=[],
        expires_delta=timedelta(seconds=-1),
    )
    with pytest.raises(TokenError):
        decode_token(token, expected_type=TokenType.ACCESS)


def test_expired_token_is_rejected_without_leeway():
    """No leeway is configured, so a token one second past expiry fails."""
    token = jwt.encode(
        _claims(exp=int(security.utcnow().timestamp()) - 1),
        TEST_KEY,
        algorithm="HS256",
    )
    with pytest.raises(TokenError):
        decode_token(token, expected_type=TokenType.ACCESS)


def test_wrong_token_type_is_rejected():
    token, _, _ = security.create_refresh_token(
        user_id=uuid.uuid4(), tenant_id=uuid.uuid4(), token_version=1
    )
    with pytest.raises(TokenError):
        decode_token(token, expected_type=TokenType.ACCESS)


def test_bad_signature_is_rejected():
    token = jwt.encode(_claims(), TEST_KEY, algorithm="HS256")
    head, body, _ = token.split(".")
    forged = f"{head}.{body}.{_b64(b'not-the-real-signature-0123456789')}"
    with pytest.raises(TokenError):
        decode_token(forged, expected_type=TokenType.ACCESS)


@pytest.mark.parametrize("claim", ["exp", "iat", "sub", "jti", "type"])
def test_missing_required_claim_is_rejected(claim):
    claims = _claims()
    claims.pop(claim)
    token = jwt.encode(claims, TEST_KEY, algorithm="HS256")
    with pytest.raises(TokenError):
        decode_token(token, expected_type=TokenType.ACCESS)


def test_short_hmac_key_emits_insecure_key_length_warning(monkeypatch):
    """PyJWT warns, rather than fails, when an HS256 key is under 32 bytes.

    The warning is asserted instead of filtered: a short SECRET_KEY is a real
    weakness, and the production guardrail (>= 32 characters) is what keeps it
    out of a deployed environment.
    """
    monkeypatch.setattr(security, "SECRET_KEY", "short-key")
    with pytest.warns(InsecureKeyLengthWarning):
        security.create_access_token(
            user_id=uuid.uuid4(), tenant_id=uuid.uuid4(), token_version=1, roles=[]
        )

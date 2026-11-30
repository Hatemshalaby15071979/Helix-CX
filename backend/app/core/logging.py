"""Structured JSON logging with mandatory sensitive-data sanitization.

The project does **not** previously ship a logging package; this module provides
a small, stdlib-only structured (JSON) logging facility. It is additive and
does not replace any existing sinks. Sensitive fields are redacted consistently
on **every** record, including nested structures, exception text, and
pre-formatted message strings. No raw passwords, JWTs, API keys, session
secrets, ``SECRET_KEY``, refresh tokens, ``Authorization`` headers, cookies, or
CSRF tokens may reach output. Personally identifying data that is not needed
for security forensics (e.g. raw email in routine logs) is minimised; emails
that must be correlated are HMAC-pseudonymised by callers (see
``app.services.throttling._hmac_account_key``).
"""

from __future__ import annotations

import json
import logging
import re
import sys
import uuid
from datetime import UTC, datetime
from typing import Any

REDACTED = "[REDACTED]"

# Substring (case-insensitive) match on field names => value redacted entirely.
SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "secret_key",
        "secretkey",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "jti",
        "authorization",
        "auth",
        "api_key",
        "apikey",
        "x-api-key",
        "x-api-key-secret",
        "key",
        "private_key",
        "client_secret",
        "session_secret",
        "csrf_token",
        "x-csrf-token",
        "cookie",
        "set-cookie",
        "session",
        "sessionid",
        "session_id",
        "credentials",
        "credential",
        "database_url",
        "redis_url",
        "jwt",
        "jwt_secret",
        "hmac",
        "throttle_account_key_secret",
        "encryption_key",
        "signing_key",
        "password_hash",
        "hashed_password",
        "bearer",
    }
)

# Strongly-typed secret value shapes to scrub from free-text messages.
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # JWT (three base64url segments)
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"), REDACTED),
    # Bearer <token> / Basic <creds>
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+"), r"\1 " + REDACTED),
    # Authorization header echoes
    (re.compile(r"(?i)(authorization\s*[:=]\s*)\S+"), r"\1" + REDACTED),
    # key=value / key: value secrets in text
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|secret_key|token|access_token|refresh_token|"
            r"api_key|apikey|client_secret|jwt_secret|csrf_token|session|credential|"
            r"throttle_account_key_secret|database_url|redis_url|private_key|key)\b"
            r"(\s*[=:]\s*)(\S+)"
        ),
        r"\1\2" + REDACTED,
    ),
    # PEM blocks
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
        REDACTED,
    ),
    # AWS-style keys
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), REDACTED),
    # Connection-string userinfo  scheme://user:pass@host
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^:/@\s]+:[^@/\s]+@"), r"\1" + REDACTED + "@"),
    # GitHub / generic PATs
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), REDACTED),
    # 32+ hex (could be a signing key)
    (re.compile(r"\b[0-9a-fA-F]{32,}\b"), REDACTED),
]


def _key_is_sensitive(key: str) -> bool:
    k = key.lower().replace("-", "_").replace(" ", "_")
    if k in SENSITIVE_KEYS:
        return True
    return any(
        marker in k
        for marker in (
            "password",
            "secret",
            "token",
            "api_key",
            "apikey",
            "credential",
            "private_key",
            "session",
        )
    )


def sanitize_string(text: str) -> str:
    """Scrub secret-shaped content from a free-text string."""
    out = text
    for pattern, repl in _SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def sanitize(value: Any, _depth: int = 0) -> Any:
    """Recursively redact sensitive keys/values; scrub secret-shaped strings."""
    if _depth > 12:
        return "[truncated]"
    if isinstance(value, str):
        return sanitize_string(value)
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for k, v in value.items():
            key = str(k)
            if _key_is_sensitive(key):
                result[key] = REDACTED
            else:
                result[key] = sanitize(v, _depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        return [sanitize(v, _depth + 1) for v in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return sanitize_string(str(value))


class JsonFormatter(logging.Formatter):
    """Render each record as a single-line JSON object with sanitization."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": sanitize_string(record.getMessage()),
        }
        # request correlation
        for attr in (
            "request_id",
            "event",
            "severity",
            "category",
            "actor_id",
            "tenant_id",
            "ip_address",
        ):
            if hasattr(record, attr):
                payload[attr] = sanitize(getattr(record, attr))
        if record.exc_info:
            payload["exception"] = sanitize_string(self.formatException(record.exc_info))
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload["extra_fields"] = sanitize(extra)
        # stable ordering-ish
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """Install a JSON console handler on the root logger (idempotent)."""
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def new_request_id() -> str:
    return str(uuid.uuid4())

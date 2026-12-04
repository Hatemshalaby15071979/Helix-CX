"""G15: public dev tenant-HMAC secret cannot be installed or retained.

Each test builds a throwaway PostgreSQL database from the real migration chain.
These tests are deliberately never skipped: they need the same PG service the
rest of the suite uses, and they prove the production guards end to end.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
from pydantic import ValidationError

from app.core.config import DEV_TENANT_CONTEXT_HMAC_SECRET_HEX, Settings, settings
from app.db.tenant_context_validation import (
    assert_tenant_context_safe,
    validate_tenant_context_mechanism,
)

BACKEND = Path(__file__).resolve().parent.parent
ROOT = BACKEND.parent

# A complete production config: other guardrails must not mask the G15 one.
BASE_PROD = {
    "ENVIRONMENT": "production",
    "DEBUG": "false",
    "SECRET_KEY": "p" * 48,
    "THROTTLE_ACCOUNT_KEY_SECRET": "t" * 48,
    "BACKEND_CORS_ORIGINS": '["https://app.example.com"]',
    "REDIS_URL": "redis://redis:6379/0",
    "API_RATE_LIMIT_ENABLED": "true",
    "CIRCUIT_BREAKER_ENABLED": "true",
    "METRICS_AUTH_TOKEN": "m" * 48,
    "OTEL_ENABLED": "true",
}


def _prod_overrides(**extra: str) -> dict[str, str]:
    return {**BASE_PROD, **extra}


def _fresh_hex() -> str:
    return hashlib.sha256(uuid.uuid4().bytes).hexdigest()


def _db_url(db_name: str) -> str:
    """Plain DSN for asyncpg/psycopg clients."""
    base = os.environ.get("TEST_DATABASE_URL", "")
    assert base.startswith("postgresql+asyncpg://"), "TEST_DATABASE_URL must be a PG DSN"
    parts = urlsplit(base)
    host = parts.hostname or "127.0.0.1"
    # Production config guard rejects loopback hosts; 0.0.0.0 connects locally but
    # is not treated as loopback by that guard. Preserve a non-loopback host for
    # loopback-configured test URLs while deriving the port from config.
    if host in {"127.0.0.1", "localhost", "::1"}:
        host = "0.0.0.0"
    port = parts.port or 5432
    userinfo = parts.netloc.rsplit("@", 1)[0] + "@" if "@" in parts.netloc else ""
    return urlunsplit(("postgresql", f"{userinfo}{host}:{port}", f"/{db_name}", "", ""))


def _sqlalchemy_db_url(db_name: str) -> str:
    return _db_url(db_name).replace("postgresql://", "postgresql+asyncpg://", 1)


def _admin_url() -> str:
    base = os.environ.get("TEST_DATABASE_URL", "")
    parts = urlsplit(base)
    return urlunsplit(("postgresql", parts.netloc, "/postgres", "", ""))


def _psycopg_url(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _ensure_runtime_role() -> None:
    conn = await asyncpg.connect(_admin_url())
    try:
        if not await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname='helix_runtime'"):
            # Match the production role contract: NOLOGIN is checked by the
            # RLS integration tests; do not mutate an existing role.
            await conn.execute(
                "CREATE ROLE helix_runtime NOSUPERUSER NOLOGIN NOBYPASSRLS NOREPLICATION"
            )
    finally:
        await conn.close()


def _alembic(db_name: str, *, keep: tuple[str, ...] = ()) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for key in ("TENANT_CONTEXT_HMAC_SECRET", "HELIX_ALLOW_DEV_TENANT_SECRET", "ENVIRONMENT"):
        env.pop(key, None)
    for key in keep:
        env[key] = os.environ[key]
    env["DATABASE_URL"] = _sqlalchemy_db_url(db_name)
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
    )


def _alembic_with(db_name: str, env_overrides: dict[str, str], *args: str):
    env = os.environ.copy()
    for key in ("TENANT_CONTEXT_HMAC_SECRET", "HELIX_ALLOW_DEV_TENANT_SECRET", "ENVIRONMENT"):
        env.pop(key, None)
    env.update(env_overrides)
    env["DATABASE_URL"] = _sqlalchemy_db_url(db_name)
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.fixture
async def throwaway_db():
    await _ensure_runtime_role()
    name = f"g15_{uuid.uuid4().hex[:12]}"
    conn = await asyncpg.connect(_admin_url())
    await conn.execute(f'CREATE DATABASE "{name}"')
    await conn.close()
    try:
        yield name
    finally:
        conn = await asyncpg.connect(_admin_url())
        await conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = $1", name
        )
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        await conn.close()


async def _stored_hex(db_name: str) -> str | None:
    conn = await asyncpg.connect(_db_url(db_name))
    try:
        row = await conn.fetchrow(
            "SELECT encode(secret,'hex') FROM app.tenant_auth_secret WHERE id=1"
        )
        return row[0] if row else None
    finally:
        await conn.close()


class TestMigrationGuard:
    async def test_production_without_secret_fails_with_actionable_message(self, throwaway_db):
        result = _alembic_with(
            throwaway_db,
            _prod_overrides(),
            "upgrade",
            "head",
        )
        assert result.returncode != 0
        assert (
            "refusing to install the public dev tenant HMAC secret" in result.stderr + result.stdout
        )
        assert "openssl rand -hex 32" in result.stderr + result.stdout

    async def test_generated_secret_is_installed_and_is_not_dev(self, throwaway_db):
        secret = _fresh_hex()
        result = _alembic_with(
            throwaway_db,
            _prod_overrides(TENANT_CONTEXT_HMAC_SECRET=secret),
            "upgrade",
            "head",
        )
        assert result.returncode == 0, result.stderr
        stored = await _stored_hex(throwaway_db)
        assert stored.lower() == secret
        assert stored.lower() != DEV_TENANT_CONTEXT_HMAC_SECRET_HEX

    async def test_dev_secret_database_is_rejected_then_rotated(self, throwaway_db, monkeypatch):
        # Build the pre-guard state using the documented test-only hatch.
        old = _alembic_with(
            throwaway_db,
            {"ENVIRONMENT": "development", "HELIX_ALLOW_DEV_TENANT_SECRET": "1"},
            "upgrade",
            "a1b2c3d4e5f6",
        )
        assert old.returncode == 0, old.stderr
        assert (await _stored_hex(throwaway_db)).lower() == DEV_TENANT_CONTEXT_HMAC_SECRET_HEX

        secret = _fresh_hex()
        blocked = _alembic_with(
            throwaway_db,
            _prod_overrides(TENANT_CONTEXT_HMAC_SECRET=secret),
            "upgrade",
            "head",
        )
        assert blocked.returncode != 0
        assert "stores the public dev tenant HMAC secret" in blocked.stderr + blocked.stdout

        rotate_env = os.environ.copy()
        rotate_env["DATABASE_URL"] = _db_url(throwaway_db)
        rotate_env["TENANT_CONTEXT_HMAC_SECRET"] = secret
        rotated = subprocess.run(
            [str(ROOT / "scripts" / "rotate_tenant_secret.sh")],
            cwd=ROOT,
            env=rotate_env,
            capture_output=True,
            text=True,
        )
        assert rotated.returncode == 0, rotated.stderr
        assert "no longer verify" in rotated.stdout
        assert (await _stored_hex(throwaway_db)).lower() == secret

        upgraded = _alembic_with(
            throwaway_db,
            _prod_overrides(TENANT_CONTEXT_HMAC_SECRET=secret),
            "upgrade",
            "head",
        )
        assert upgraded.returncode == 0, upgraded.stderr

        monkeypatch.setattr(settings, "TENANT_CONTEXT_HMAC_SECRET", secret)
        runtime_dsn = _psycopg_url(_db_url(throwaway_db)).replace(
            "postgres:pg@", "helix_runtime_test:helix_runtime_test@"
        )
        results = await validate_tenant_context_mechanism(runtime_dsn)
        assert_tenant_context_safe(results)
        assert results["public_dev_secret_not_accepted"] is True

    async def test_hatch_is_logged_and_rejected_with_stored_dev_secret(self, throwaway_db):
        # The hatch permits the OLD migration to install the dev key; the new
        # head still refuses a database that actually stores it.
        old = _alembic_with(
            throwaway_db,
            {"ENVIRONMENT": "development", "HELIX_ALLOW_DEV_TENANT_SECRET": "1"},
            "upgrade",
            "a1b2c3d4e5f6",
        )
        assert old.returncode == 0, old.stderr
        result = _alembic_with(
            throwaway_db,
            {"ENVIRONMENT": "development", "HELIX_ALLOW_DEV_TENANT_SECRET": "1"},
            "upgrade",
            "head",
        )
        assert "TEST-ONLY HATCH ACTIVE" in result.stdout + result.stderr
        assert result.returncode != 0
        assert "stores the public dev tenant HMAC secret" in result.stderr

    async def test_hatch_is_rejected_in_production(self, throwaway_db):
        result = _alembic_with(
            throwaway_db,
            _prod_overrides(HELIX_ALLOW_DEV_TENANT_SECRET="1"),
            "upgrade",
            "head",
        )
        assert result.returncode != 0
        assert "rejected when ENVIRONMENT=production" in result.stderr + result.stdout

    async def test_downgrade_and_upgrade_cycle(self, throwaway_db):
        secret = _fresh_hex()
        cfg = _prod_overrides(TENANT_CONTEXT_HMAC_SECRET=secret)
        up = _alembic_with(throwaway_db, cfg, "upgrade", "head")
        assert up.returncode == 0, up.stderr
        down = _alembic_with(throwaway_db, cfg, "downgrade", "-1")
        assert down.returncode == 0, down.stderr
        again = _alembic_with(throwaway_db, cfg, "upgrade", "head")
        assert again.returncode == 0, again.stderr


class TestConfigAndPreflight:
    def test_production_config_rejects_dev_secret(self):
        with pytest.raises(ValidationError) as exc:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET=DEV_TENANT_CONTEXT_HMAC_SECRET_HEX,
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
                SECRET_KEY="b" * 32,
                DEBUG=False,
                API_RATE_LIMIT_ENABLED=True,
                CIRCUIT_BREAKER_ENABLED=True,
                METRICS_AUTH_TOKEN="m" * 48,
                OTEL_ENABLED=True,
            )
        assert "public development key" in str(exc.value)

    async def test_startup_refuses_when_public_dev_secret_is_accepted(
        self, throwaway_db, monkeypatch
    ):
        old = _alembic_with(
            throwaway_db,
            {"ENVIRONMENT": "development", "HELIX_ALLOW_DEV_TENANT_SECRET": "1"},
            "upgrade",
            "a1b2c3d4e5f6",
        )
        assert old.returncode == 0, old.stderr
        monkeypatch.setattr(
            settings, "TENANT_CONTEXT_HMAC_SECRET", DEV_TENANT_CONTEXT_HMAC_SECRET_HEX
        )
        runtime_dsn = _psycopg_url(_db_url(throwaway_db)).replace(
            "postgres:pg@", "helix_runtime_test:helix_runtime_test@"
        )
        results = await validate_tenant_context_mechanism(runtime_dsn)
        assert results["public_dev_secret_not_accepted"] is False
        with pytest.raises(RuntimeError, match="public development tenant secret"):
            assert_tenant_context_safe(results)

    async def test_preflight_rejects_database_holding_dev_secret(self, throwaway_db):
        old = _alembic_with(
            throwaway_db,
            {"ENVIRONMENT": "development", "HELIX_ALLOW_DEV_TENANT_SECRET": "1"},
            "upgrade",
            "a1b2c3d4e5f6",
        )
        assert old.returncode == 0, old.stderr
        env = os.environ.copy()
        env["DATABASE_URL"] = _db_url(throwaway_db)
        result = subprocess.run(
            [str(ROOT / "scripts" / "preflight_db.sh")],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode != 0
        assert "public development key" in result.stderr + result.stdout

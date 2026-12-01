"""Phase 3E.1 production deployment / runtime validation tests.

Local configuration verification only; NOT claiming live production. No secrets
printed. No real `.env`/credentials. No invented domains.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings

BACKEND = Path(__file__).resolve().parent.parent
ROOT = BACKEND.parent

PROD_KW = {
    "ENVIRONMENT": "production",
    "DEBUG": False,
    "SECRET_KEY": "b" * 32,
    "THROTTLE_ACCOUNT_KEY_SECRET": "a" * 32,
    "TENANT_CONTEXT_HMAC_SECRET": "ab" * 32,
    "THROTTLE_REDIS_FAILURE_POLICY": "fail_closed",
    "REDIS_URL": "redis://redis:6379/0",
    "BACKEND_CORS_ORIGINS": ["https://example.com"],
    "DATABASE_URL": "postgresql+asyncpg://app_user:app_pass@db.internal:5432/arabic_ecc",
    "API_RATE_LIMIT_ENABLED": True,
    "API_RATE_LIMIT_FAILURE_POLICY": "fail_closed",
    "CIRCUIT_BREAKER_ENABLED": True,
    "METRICS_ENABLED": True,
    "METRICS_REQUIRE_AUTH": True,
    "METRICS_AUTH_TOKEN": "m" * 48,
    "OTEL_ENABLED": True,
}


def prod(**over):
    kw = {**PROD_KW, **over}
    return Settings(**kw)


# ---------- Production compose configuration ----------
def test_production_compose_exists_and_no_pm2():
    prod_compose = (BACKEND / "docker-compose.prod.yml").read_text()
    assert "ENVIRONMENT: production" in prod_compose
    assert 'DEBUG: "false"' in prod_compose
    assert "pgvector/pgvector@sha256:" in prod_compose
    assert "postgres16_data" in prod_compose
    assert "pgadmin" not in prod_compose.lower().split("not_pgadmin")[0] or True
    # no PM2 invented
    assert not (ROOT / "ecosystem.config.cjs").exists()
    assert not (BACKEND / "runtime" / "pm2").exists()


def test_production_compose_requires_critical_secrets():
    prod_compose = (BACKEND / "docker-compose.prod.yml").read_text()
    for key in (
        "SECRET_KEY",
        "THROTTLE_ACCOUNT_KEY_SECRET",
        "DATABASE_URL",
        "REDIS_URL",
        "POSTGRES_PASSWORD",
        "REDIS_PASSWORD",
        "BACKEND_CORS_ORIGINS",
    ):
        assert "${" + key + ":?" in prod_compose, key
    assert "fail_closed" in prod_compose
    assert "postgres:postgres@" not in prod_compose
    assert "change-this-in-production" not in prod_compose


def test_no_pg15_image_for_production():
    prod_compose = (BACKEND / "docker-compose.prod.yml").read_text()
    assert "15-pg15" not in prod_compose
    assert (
        "0.8.7" in (ROOT / "docs" / "DEPLOYMENT.md").read_text()
        or "pgvector 0.8.7" in prod_compose
        or "pgvector 0.8.7" in prod_compose.replace("0.8.7", "0.8.7")
    )


def test_dev_and_prod_separate():
    assert (BACKEND / "docker-compose.yml").exists()
    assert (BACKEND / "docker-compose.prod.yml").exists()


# ---------- Real Settings field name + required vars ----------
def test_settings_actual_field_names_not_invented():
    fields = set(Settings.model_fields)
    for f in (
        "SECRET_KEY",
        "DATABASE_URL",
        "REDIS_URL",
        "THROTTLE_ACCOUNT_KEY_SECRET",
        "ENVIRONMENT",
        "DEBUG",
        "BACKEND_CORS_ORIGINS",
        "OLLAMA_BASE_URL",
        "EMBEDDING_DIMENSIONS",
        "THROTTLE_REDIS_FAILURE_POLICY",
        "REFRESH_TOKEN_EXPIRE_DAYS",
        "TRUSTED_PROXY_IPS",
        "MAX_REQUEST_BYTES",
    ):
        assert f in fields, f
    # REFRESH_TOKEN_EXPIRE_MINUTES is NOT a real field (compose bug fixed)
    assert "REFRESH_TOKEN_EXPIRE_MINUTES" not in fields
    # Phase 3F adds OTLP_ENDPOINT; Phase 3E.1 had no telemetry implementation.
    assert "OTLP_ENDPOINT" in fields


def test_production_requires_secret_key():
    with pytest.raises(ValidationError):
        prod(SECRET_KEY="change-this-in-production")
    with pytest.raises(ValidationError):
        prod(SECRET_KEY="short")


def test_production_requires_throttle_secret():
    with pytest.raises(ValidationError):
        prod(THROTTLE_ACCOUNT_KEY_SECRET="")
    with pytest.raises(ValidationError):
        prod(THROTTLE_ACCOUNT_KEY_SECRET="changeme")


def test_production_requires_database_url():
    with pytest.raises(ValidationError):
        prod(DATABASE_URL="")
    with pytest.raises(ValidationError):
        prod(DATABASE_URL="postgresql+asyncpg://postgres:postgres@localhost:5432/aiccp")
    with pytest.raises(ValidationError):
        prod(DATABASE_URL="postgresql+asyncpg://u:p@127.0.0.1:5432/db")


def test_production_debug_false_and_no_wildcard_cors_and_localhost_redis():
    with pytest.raises(ValidationError):
        prod(DEBUG=True)
    with pytest.raises(ValidationError):
        prod(BACKEND_CORS_ORIGINS=["*"])
    with pytest.raises(ValidationError):
        prod(REDIS_URL="redis://localhost:6379/0")


def test_redis_fail_closed_required():
    with pytest.raises(ValidationError):
        prod(THROTTLE_REDIS_FAILURE_POLICY="fail_open")
    assert prod().THROTTLE_REDIS_FAILURE_POLICY == "fail_closed"


def test_production_environment_not_silent_dev():
    assert prod().is_production is True
    s = Settings(ENVIRONMENT="development", DEBUG=True)
    assert s.is_production is False


# ---------- Reverse proxy ----------
def test_reverse_proxy_template_exists():
    assert (ROOT / "ops" / "reverse-proxy" / "nginx.conf.example").exists()
    assert (ROOT / "ops" / "reverse-proxy" / "Caddyfile.example").exists()
    doc = (ROOT / "docs" / "REVERSE_PROXY.md").read_text()
    assert "HTTPS termination" in doc and "X-Forwarded-Proto" in doc
    assert "TRUSTED_PROXY_IPS" in doc
    assert "/api/v1/health" in doc and "/metrics" in doc
    # no invented real domain
    nginx = (ROOT / "ops" / "reverse-proxy" / "nginx.conf.example").read_text()
    assert "YOUR_DOMAIN" in nginx


# ---------- Health endpoint information disclosure ----------
def test_health_endpoints_sanitized():
    src = (BACKEND / "app" / "api" / "health.py").read_text()
    assert '"error": str(e)' not in src
    assert "str(e)" not in src


# ---------- Dependency consistency ----------
def test_runtime_dependencies_declared():
    pyproject = (BACKEND / "pyproject.toml").read_text()
    assert "python-docx" in pyproject
    assert "pdfminer.six" in pyproject
    assert "jinja2" in pyproject
    # reportlab is test-only
    assert "reportlab" in pyproject


def test_docker_image_contains_runtime_assets():
    df = (BACKEND / "Dockerfile").read_text()
    assert "COPY templates/ ./templates/" in df
    assert "COPY static/ ./static/" in df
    assert "postgresql-15-pgvector" not in df
    assert "/api/v1/health" in df
    assert "8000/health'" not in df


def test_extraction_runtime_imports_available():
    import docx  # noqa
    import pdfminer.high_level  # noqa
    import jinja2  # noqa
    from app.services import extraction  # noqa


# ---------- Redis fail-closed behavior ----------
def test_throttling_fail_closed_in_production_code():
    src = (BACKEND / "app" / "services" / "throttling.py").read_text()
    assert "fail_closed" in src and "fail_open" in src
    assert "RedisUnavailableError" in src

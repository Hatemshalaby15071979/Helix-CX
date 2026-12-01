"""Tests for production configuration guardrails.

Tests the Settings model validator `_production_guardrails` in `app.core.config`
and the `verify_redis_available` helper in `app.services.throttling`.

No existing test file covers these specific production guardrails; the closest is
`test_login_throttling.py::TestConfiguration` which only checks that settings
exist and have reasonable defaults.
"""

import pytest
from pydantic import ValidationError

from app.core.config import Settings, log_active_waivers

# A production config that satisfies every G6 guardrail. Individual tests
# override exactly one field to prove that field is mandatory.
PROD_BASE = {
    "ENVIRONMENT": "production",
    "TENANT_CONTEXT_HMAC_SECRET": "ab" * 32,
    "THROTTLE_ACCOUNT_KEY_SECRET": "a" * 32,
    "REDIS_URL": "redis://redis:6379/0",
    "THROTTLE_REDIS_FAILURE_POLICY": "fail_closed",
    "SECRET_KEY": "b" * 32,
    "DEBUG": False,
    "BACKEND_CORS_ORIGINS": ["https://example.com"],
    "DATABASE_URL": "postgresql+asyncpg://app:pw@db:5432/app",
    "API_RATE_LIMIT_ENABLED": True,
    "API_RATE_LIMIT_FAILURE_POLICY": "fail_closed",
    "CIRCUIT_BREAKER_ENABLED": True,
    "METRICS_ENABLED": True,
    "METRICS_REQUIRE_AUTH": True,
    "METRICS_AUTH_TOKEN": "m" * 48,
    "OTEL_ENABLED": True,
}


class TestProductionGuardrails:
    """Test that production guardrails reject unsafe defaults."""

    def test_production_rejects_empty_throttle_secret(self):
        """Production must reject empty THROTTLE_ACCOUNT_KEY_SECRET."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="",
                SECRET_KEY="a" * 32,
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert "THROTTLE_ACCOUNT_KEY_SECRET must be set in production" in str(exc_info.value)

    def test_production_rejects_placeholder_throttle_secret(self):
        """Production must reject placeholder THROTTLE_ACCOUNT_KEY_SECRET."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="changeme",
                SECRET_KEY="a" * 32,
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert "THROTTLE_ACCOUNT_KEY_SECRET is a placeholder" in str(exc_info.value)

    def test_production_rejects_short_throttle_secret(self):
        """Production must reject THROTTLE_ACCOUNT_KEY_SECRET shorter than 32 chars."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 31,
                SECRET_KEY="a" * 32,
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert "THROTTLE_ACCOUNT_KEY_SECRET must be at least 32 characters" in str(exc_info.value)

    @pytest.mark.parametrize(
        "url,host_desc",
        [
            ("redis://localhost:6379/0", "localhost"),
            ("redis://127.0.0.1:6379/0", "127.0.0.1"),
            ("redis://[::1]:6379/0", "::1"),
        ],
    )
    def test_production_rejects_localhost_redis_url(self, url, host_desc):
        """Production must reject REDIS_URL pointing at localhost."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
                REDIS_URL=url,
                SECRET_KEY="a" * 32,
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert f"REDIS_URL points at {host_desc!r}" in str(exc_info.value)

    def test_production_rejects_fail_open_policy(self):
        """Production must reject THROTTLE_REDIS_FAILURE_POLICY=fail_open."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
                REDIS_URL="redis://redis:6379/0",
                THROTTLE_REDIS_FAILURE_POLICY="fail_open",
                SECRET_KEY="a" * 32,
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert "THROTTLE_REDIS_FAILURE_POLICY must not be 'fail_open' in production" in str(
            exc_info.value
        )

    def test_production_rejects_debug_true(self):
        """Production must reject DEBUG=true."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
                SECRET_KEY="a" * 32,
                DEBUG=True,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert "DEBUG must be false in production" in str(exc_info.value)

    def test_production_rejects_wildcard_cors(self):
        """Production must reject wildcard in BACKEND_CORS_ORIGINS."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
                SECRET_KEY="a" * 32,
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["*"],
            )
        assert "BACKEND_CORS_ORIGINS must not contain '*' in production" in str(exc_info.value)

    def test_production_rejects_placeholder_secret_key(self):
        """Production must reject placeholder SECRET_KEY."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
                SECRET_KEY="change-this-in-production",
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert "SECRET_KEY is a placeholder" in str(exc_info.value)

    def test_production_rejects_short_secret_key(self):
        """Production must reject SECRET_KEY shorter than 32 chars."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
                SECRET_KEY="a" * 31,
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert "SECRET_KEY must be at least 32 characters" in str(exc_info.value)


class TestNonProductionTolerance:
    """Test that non-production environments tolerate development defaults."""

    def test_development_allows_empty_throttle_secret(self):
        """Development allows empty THROTTLE_ACCOUNT_KEY_SECRET."""
        settings = Settings(
            ENVIRONMENT="development",
            THROTTLE_ACCOUNT_KEY_SECRET="",
        )
        assert settings.THROTTLE_ACCOUNT_KEY_SECRET == ""

    def test_development_allows_placeholder_throttle_secret(self):
        """Development allows placeholder THROTTLE_ACCOUNT_KEY_SECRET."""
        settings = Settings(
            ENVIRONMENT="development",
            THROTTLE_ACCOUNT_KEY_SECRET="changeme",
        )
        assert settings.THROTTLE_ACCOUNT_KEY_SECRET == "changeme"

    def test_development_allows_short_throttle_secret(self):
        """Development allows short THROTTLE_ACCOUNT_KEY_SECRET."""
        settings = Settings(
            ENVIRONMENT="development",
            THROTTLE_ACCOUNT_KEY_SECRET="short",
        )
        assert settings.THROTTLE_ACCOUNT_KEY_SECRET == "short"

    def test_development_allows_localhost_redis_url(self):
        """Development allows REDIS_URL pointing at localhost."""
        for host in ["localhost", "127.0.0.1", "::1"]:
            settings = Settings(
                ENVIRONMENT="development",
                REDIS_URL=f"redis://{host}:6379/0",
            )
            assert settings.REDIS_URL == f"redis://{host}:6379/0"

    def test_development_allows_fail_open_policy(self):
        """Development allows THROTTLE_REDIS_FAILURE_POLICY=fail_open."""
        settings = Settings(
            ENVIRONMENT="development",
            THROTTLE_REDIS_FAILURE_POLICY="fail_open",
        )
        assert settings.THROTTLE_REDIS_FAILURE_POLICY == "fail_open"

    def test_staging_allows_development_defaults(self):
        """Staging allows development defaults (not production)."""
        settings = Settings(
            ENVIRONMENT="staging",
            THROTTLE_ACCOUNT_KEY_SECRET="",
            REDIS_URL="redis://localhost:6379/0",
            THROTTLE_REDIS_FAILURE_POLICY="fail_open",
        )
        assert settings.THROTTLE_ACCOUNT_KEY_SECRET == ""
        assert settings.REDIS_URL == "redis://localhost:6379/0"
        assert settings.THROTTLE_REDIS_FAILURE_POLICY == "fail_open"

    def test_case_insensitive_production(self):
        """PRODUCTION, Production, production all trigger guardrails."""
        for env in ["PRODUCTION", "Production", "production"]:
            with pytest.raises(ValidationError) as exc_info:
                Settings(
                    ENVIRONMENT=env,
                    THROTTLE_ACCOUNT_KEY_SECRET="",
                    SECRET_KEY="a" * 32,
                    DEBUG=False,
                    BACKEND_CORS_ORIGINS=["https://example.com"],
                )
            assert "THROTTLE_ACCOUNT_KEY_SECRET must be set" in str(exc_info.value)


class TestValidProductionConfig:
    """Test that valid production configuration is accepted."""

    def test_valid_production_config_accepted(self):
        """Valid production config with all required settings passes."""
        settings = Settings(
            ENVIRONMENT="production",
            TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
            THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
            REDIS_URL="redis://redis:6379/0",
            THROTTLE_REDIS_FAILURE_POLICY="fail_closed",
            SECRET_KEY="b" * 32,
            DEBUG=False,
            BACKEND_CORS_ORIGINS=["https://example.com", "https://api.example.com"],
            DATABASE_URL="postgresql+asyncpg://app_user:app_pass@db.internal:5432/arabic_ecc",
            API_RATE_LIMIT_ENABLED=True,
            CIRCUIT_BREAKER_ENABLED=True,
            METRICS_AUTH_TOKEN="m" * 48,
            OTEL_ENABLED=True,
        )
        assert settings.is_production is True
        assert settings.THROTTLE_ACCOUNT_KEY_SECRET == "a" * 32
        assert settings.REDIS_URL == "redis://redis:6379/0"
        assert settings.THROTTLE_REDIS_FAILURE_POLICY == "fail_closed"

    def test_production_with_redis_service_host_accepted(self):
        """Production accepts REDIS_URL with service host (not localhost)."""
        settings = Settings(
            ENVIRONMENT="production",
            TENANT_CONTEXT_HMAC_SECRET="ab" * 32,
            THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
            REDIS_URL="redis://my-redis-service:6379/0",
            THROTTLE_REDIS_FAILURE_POLICY="fail_closed",
            SECRET_KEY="b" * 32,
            DEBUG=False,
            BACKEND_CORS_ORIGINS=["https://example.com"],
            DATABASE_URL="postgresql+asyncpg://app_user:app_pass@db.internal:5432/arabic_ecc",
            API_RATE_LIMIT_ENABLED=True,
            CIRCUIT_BREAKER_ENABLED=True,
            METRICS_AUTH_TOKEN="m" * 48,
            OTEL_ENABLED=True,
        )
        assert settings.REDIS_URL == "redis://my-redis-service:6379/0"


class TestStartupRedisCheck:
    """Test startup Redis connectivity verification behavior."""

    @pytest.mark.asyncio
    async def test_startup_check_passes_when_redis_available(self):
        """Startup check passes when Redis is reachable."""
        from unittest.mock import AsyncMock, patch

        from app.services.throttling import verify_redis_available

        with patch("app.services.throttling._get_redis_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.ping.return_value = True
            mock_client.aclose = AsyncMock()
            mock_get_client.return_value = mock_client

            await verify_redis_available(timeout=1.0)
            mock_client.ping.assert_called_once_with()
            mock_client.aclose.assert_called_once()

    @pytest.mark.asyncio
    async def test_startup_check_fails_when_redis_unavailable(self):
        """Startup check raises when Redis is unreachable."""
        from unittest.mock import AsyncMock, patch

        import redis.asyncio as redis

        from app.services.throttling import verify_redis_available

        with patch("app.services.throttling._get_redis_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.ping.side_effect = redis.ConnectionError("Connection refused")
            mock_client.aclose = AsyncMock()
            mock_get_client.return_value = mock_client

            with pytest.raises(redis.ConnectionError):
                await verify_redis_available(timeout=1.0)
            mock_client.aclose.assert_called_once()

    @pytest.mark.asyncio
    async def test_startup_check_timeout_respected(self):
        """Startup check respects timeout parameter."""
        from unittest.mock import AsyncMock, patch

        from app.services.throttling import verify_redis_available

        with patch("app.services.throttling._get_redis_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.ping.return_value = True
            mock_client.aclose = AsyncMock()
            mock_get_client.return_value = mock_client

            await verify_redis_available(timeout=5.0)
            mock_client.ping.assert_called_once_with()

    @pytest.mark.asyncio
    async def test_startup_check_closes_client_on_success(self):
        """Startup check closes Redis client on success."""
        from unittest.mock import AsyncMock, patch

        from app.services.throttling import verify_redis_available

        with patch("app.services.throttling._get_redis_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.ping.return_value = True
            mock_client.aclose = AsyncMock()
            mock_get_client.return_value = mock_client

            await verify_redis_available()
            mock_client.aclose.assert_called_once()

    @pytest.mark.asyncio
    async def test_startup_check_closes_client_on_failure(self):
        """Startup check closes Redis client on failure."""
        from unittest.mock import AsyncMock, patch

        import redis.asyncio as redis

        from app.services.throttling import verify_redis_available

        with patch("app.services.throttling._get_redis_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.ping.side_effect = redis.ConnectionError("Connection refused")
            mock_client.aclose = AsyncMock()
            mock_get_client.return_value = mock_client

            with pytest.raises(redis.ConnectionError):
                await verify_redis_available()
            mock_client.aclose.assert_called_once()

    @pytest.mark.redis_live
    @pytest.mark.asyncio
    async def test_startup_check_works_with_real_redis_client(self, redis_live):
        """A real redis-py client must accept the startup probe.

        redis-py 8.x forwards extra ``ping`` kwargs to the response callback,
        so passing ``timeout=`` used to abort application startup with
        ``TypeError: <lambda>() got an unexpected keyword argument 'timeout'``.
        The mock-based tests above cannot catch that; this one uses the
        real client against the live Redis service.
        """
        from app.services.throttling import verify_redis_available

        await verify_redis_available(timeout=2.0)


class TestTenantContextHmacGuardrail:
    """Production must not run with a guessable tenant-authentication key."""

    def test_production_rejects_empty_hmac_secret(self):
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="",
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
                SECRET_KEY="a" * 32,
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert "refusing to install the public dev tenant HMAC secret" in str(exc_info.value)

    def test_production_rejects_short_hmac_secret(self):
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                ENVIRONMENT="production",
                TENANT_CONTEXT_HMAC_SECRET="abcd",
                THROTTLE_ACCOUNT_KEY_SECRET="a" * 32,
                SECRET_KEY="a" * 32,
                DEBUG=False,
                BACKEND_CORS_ORIGINS=["https://example.com"],
            )
        assert "at least 32 bytes" in str(exc_info.value)


class TestProductionGuardrailEnforcementG6:
    """Every G6 guardrail fails when missing; the only waiver is logged."""

    @pytest.mark.parametrize(
        "override,message",
        [
            ({"API_RATE_LIMIT_ENABLED": False}, "API_RATE_LIMIT_ENABLED must be true"),
            (
                {"API_RATE_LIMIT_FAILURE_POLICY": "fail_open"},
                "API_RATE_LIMIT_FAILURE_POLICY must be 'fail_closed'",
            ),
            ({"CIRCUIT_BREAKER_ENABLED": False}, "CIRCUIT_BREAKER_ENABLED must be true"),
            (
                {"METRICS_AUTH_TOKEN": ""},
                "METRICS_AUTH_TOKEN must be set when /metrics is exposed",
            ),
            (
                {"METRICS_REQUIRE_AUTH": False},
                "METRICS_REQUIRE_AUTH must be true when /metrics is exposed",
            ),
            (
                {"OTEL_ENABLED": False},
                "OTEL_ENABLED=false requires a non-empty OTEL_WAIVER_REASON",
            ),
            (
                {"OTEL_ENABLED": False, "OTEL_WAIVER_REASON": " "},
                "OTEL_ENABLED=false requires a non-empty OTEL_WAIVER_REASON",
            ),
            (
                {"OTEL_WAIVER_REASON": "collector pending"},
                "OTEL_WAIVER_REASON must be empty when OTEL_ENABLED=true",
            ),
        ],
    )
    def test_guardrail_fails_when_missing(self, override, message):
        with pytest.raises(ValidationError) as exc_info:
            Settings(**{**PROD_BASE, **override})
        assert message in str(exc_info.value)

    def test_metrics_can_be_disabled_without_a_token(self):
        settings = Settings(**{**PROD_BASE, "METRICS_ENABLED": False, "METRICS_AUTH_TOKEN": ""})
        assert settings.METRICS_ENABLED is False
        assert settings.API_RATE_LIMIT_ENABLED is True
        assert settings.CIRCUIT_BREAKER_ENABLED is True

    def test_otel_waiver_is_accepted_and_logged(self):
        reason = "no OTLP collector in this deployment; owner-approved OPS-123"
        settings = Settings(**{**PROD_BASE, "OTEL_ENABLED": False, "OTEL_WAIVER_REASON": reason})
        assert settings.active_waivers() == {"OTEL_ENABLED": reason}

        lines: list[str] = []
        log_active_waivers(settings, lines.append)
        assert lines == [f"[startup] guardrail waiver OTEL_ENABLED: {reason}"]

    def test_no_waiver_is_active_when_otel_enabled(self):
        settings = Settings(**PROD_BASE)
        assert settings.active_waivers() == {}
        lines: list[str] = []
        log_active_waivers(settings, lines.append)
        assert lines == []

    def test_waivers_are_inactive_outside_production(self):
        settings = Settings(
            ENVIRONMENT="development",
            OTEL_ENABLED=False,
            OTEL_WAIVER_REASON="dev does not need a collector",
        )
        assert settings.active_waivers() == {}

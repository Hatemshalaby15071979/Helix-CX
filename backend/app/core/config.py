"""Application configuration using Pydantic Settings."""

import hashlib
import os
from collections.abc import Callable
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# A value that must never reach production. Anything shorter than 32 characters
# is also rejected there: HS256 keys below that size are brute-forceable.
PLACEHOLDER_SECRETS = frozenset(
    {
        "change-this-in-production",
        "changeme",
        "secret",
        "secret-key",
        "your-secret-key",
    }
)
MIN_SECRET_LENGTH = 32

# G16: maximum allowed retention window in days for chat/voice data
MAX_RETENTION_DAYS = 365

# Public, development-only tenant HMAC key. It is deliberately derivable so it
# can be rejected by production guardrails, migrations and preflight checks.
DEV_TENANT_CONTEXT_HMAC_SECRET_HEX = hashlib.sha256(b"helix-cx-dev-tenant-context-key").hexdigest()

# Development-only DATABASE_URL default; rejected in production.
_DEFAULT_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5432/aiccp"

# G13: fields whose values are secrets or embed credentials. A production
# deployment must not carry a template placeholder in any of them.
SECRET_FIELDS = (
    "SECRET_KEY",
    "THROTTLE_ACCOUNT_KEY_SECRET",
    "TENANT_CONTEXT_HMAC_SECRET",
)
CREDENTIAL_FIELDS = SECRET_FIELDS + (
    "DATABASE_URL",
    "REDIS_URL",
    "METRICS_AUTH_TOKEN",
    "OTEL_EXPORTER_OTLP_HEADERS",
    "VOICE_STT_URL",
    "VOICE_TTS_URL",
    "VOICE_PROVIDER_API_KEY",
)
PLACEHOLDER_MARKERS = ("change_me", "change-me", "changeme")


class Settings(BaseSettings):
    """Application settings."""

    model_config = SettingsConfigDict(
        case_sensitive=False,
        env_file=".env",
        env_file_encoding="utf-8",
    )

    # Database
    DATABASE_URL: str = Field(
        default=_DEFAULT_DATABASE_URL,
        description="PostgreSQL database URL",
    )

    # Redis
    REDIS_URL: str = Field(
        default="redis://localhost:6379/0",
        description="Redis URL for caching and sessions",
    )

    # Ollama LLM
    OLLAMA_BASE_URL: str = Field(
        default="http://localhost:11434",
        description="Ollama base URL for local LLM inference",
    )
    EMBEDDING_MODEL: str = Field(
        default="nomic-embed-text:latest", description="Embedding model name"
    )
    # The chat model must exist on the provider: without it every answer
    # attempt ends in ``provider_unavailable``. The default names the model
    # that is actually pulled in this deployment (qwen3.5, 9B, Arabic-capable,
    # 768-dim compatible with the embedding side's context). Verified against
    # the running provider on 2026-11-27.
    CHAT_MODEL: str = Field(default="qwen3.5:9b-heretic", description="Chat model name")
    CHAT_PROBE_ON_STARTUP: bool = Field(
        default=True,
        description="Verify the chat model is present on the provider at startup",
    )

    # Embeddings
    # 768 is the measured output size of nomic-embed-text:latest (nomic-bert,
    # 137M params, F16). Verified against the running provider on 2026-11-27:
    # scripts/audit/evidence/embedding_provider_probe.json
    EMBEDDING_DIMENSIONS: int = Field(
        default=768,
        description="Output dimensionality of EMBEDDING_MODEL; must match every vector column",
    )
    EMBEDDING_TIMEOUT_SECONDS: float = Field(
        default=60.0, description="Per-request timeout for the embedding provider"
    )
    EMBEDDING_BATCH_SIZE: int = Field(
        default=16, description="Number of texts sent per embedding request"
    )
    EMBEDDING_NORM_TOLERANCE: float = Field(
        default=1e-3,
        description="Allowed deviation from unit L2 norm before the client normalises explicitly",
    )
    EMBEDDING_PROBE_ON_STARTUP: bool = Field(
        default=True,
        description="Verify provider dimensionality at startup and refuse to run on mismatch",
    )

    # Security
    SECRET_KEY: str = Field(
        default="change-this-in-production", description="Secret key for JWT signing"
    )
    JWT_ALGORITHM: str = Field(default="HS256", description="JWT signing algorithm")
    # HMAC key used to mint the tenant-authentication token that PostgreSQL's
    # SECURITY DEFINER verifier checks. Must be a hex-encoded 32-byte key and
    # MUST match the secret provisioned by the P4 tenant-identity migration.
    # Dev default only; production requires an explicit unique value.
    TENANT_CONTEXT_HMAC_SECRET: str = Field(
        default="",
        description="Hex-encoded HMAC key for authenticated tenant context (empty = dev default)",
    )
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(
        default=30, description="Access token expiration in minutes"
    )
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(
        default=7, description="Refresh token expiration in days"
    )

    # G8: Argon2id password hashing. The lower bounds are the OWASP minimums
    # (m=19456 KiB, t=2, p=1); the ceilings prevent a misconfiguration from
    # exhausting memory or CPU. Bounds apply in every environment, not just
    # production, so tests cannot silently use a weaker hash.
    ARGON2_MEMORY_COST_KIB: int = Field(
        default=19456,
        ge=19456,
        le=1048576,
        description="Argon2id memory cost in KiB (OWASP minimum: 19456)",
    )
    ARGON2_TIME_COST: int = Field(
        default=6,
        ge=2,
        le=10,
        description=(
            "Argon2id iteration count (OWASP minimum: 2). Default 6 measured "
            "at ~57 ms median on the pilot host, clearing the E3 50 ms target "
            "without raising memory (N11)."
        ),
    )
    ARGON2_PARALLELISM: int = Field(
        default=1,
        ge=1,
        le=16,
        description="Argon2id parallelism (OWASP minimum: 1)",
    )
    PASSWORD_REHASH_ON_LOGIN: bool = Field(
        default=True,
        description="Transparently upgrade legacy bcrypt/old-parameter hashes on login",
    )

    # Brute-force protection
    MAX_FAILED_LOGINS: int = Field(
        default=5, description="Failed attempts before an account is locked"
    )
    LOCKOUT_MINUTES: int = Field(default=15, description="Lockout duration in minutes")

    # Redis login throttling (per-IP and per-account)
    THROTTLE_IP_WINDOW_SECONDS: int = Field(
        default=60, description="Time window for per-IP login attempt counting"
    )
    THROTTLE_IP_MAX_ATTEMPTS: int = Field(
        default=10, description="Max login attempts per IP per window before 429"
    )
    THROTTLE_ACCOUNT_WINDOW_SECONDS: int = Field(
        default=300, description="Time window for per-account login attempt counting"
    )
    THROTTLE_ACCOUNT_MAX_ATTEMPTS: int = Field(
        default=20, description="Max login attempts per account per window before 429"
    )
    # HMAC secret for digesting account identifiers in Redis keys (never raw email)
    THROTTLE_ACCOUNT_KEY_SECRET: str = Field(
        default="", description="Secret for HMAC-SHA256 of normalized email in throttle keys"
    )

    # Trusted proxy configuration (for X-Forwarded-For resolution)
    TRUSTED_PROXY_IPS: list[str] = Field(
        default_factory=list,
        description="Comma-separated list of trusted proxy IPs/CIDRs; empty disables header trust",
    )

    # Redis failure policy
    THROTTLE_REDIS_FAILURE_POLICY: str = Field(
        default="fail_closed",
        description=(
            "Behavior when Redis is unavailable: 'fail_closed' (deny) or 'fail_open' (allow)"
        ),
    )

    # Progressive lockout (optional)
    ENABLE_PROGRESSIVE_LOCKOUT: bool = Field(
        default=False, description="Enable progressive lockout duration on repeated lockouts"
    )
    MAX_LOCKOUT_MINUTES: int = Field(
        default=480, description="Maximum lockout duration in minutes (8 hours)"
    )

    # Tenant
    DEFAULT_TENANT_ID: str | None = Field(
        default=None, description="Default tenant ID for single-tenant mode"
    )

    # Environment
    ENVIRONMENT: str = Field(
        default="development",
        description="Environment (development, staging, production)",
    )
    DEBUG: bool = Field(default=True, description="Debug mode")

    # API
    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "AICCP"

    # CORS
    BACKEND_CORS_ORIGINS: list[str] = [
        "http://localhost",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:8000",
    ]

    # ---- Phase 3F: observability & resilience ----
    # Metrics
    METRICS_ENABLED: bool = Field(default=True, description="Expose /metrics endpoint")
    METRICS_REQUIRE_AUTH: bool = Field(default=True, description="Require token for /metrics")
    METRICS_AUTH_TOKEN: str = Field(
        default="", description="Token guarding /metrics when auth required"
    )

    # General-purpose API rate limiting (separate from Phase 3B login throttle)
    API_RATE_LIMIT_ENABLED: bool = Field(
        default=False,
        description="Enable Redis-backed API rate limiting (set true in production with Redis)",
    )
    API_RATE_LIMIT_FAILURE_POLICY: str = Field(
        default="fail_closed", description="fail_closed or fail_open"
    )
    API_RATE_LIMIT_DEFAULT_RPM: int = Field(
        default=300, description="Requests per minute per client"
    )
    API_RATE_LIMIT_USER_RPM: int = Field(
        default=600, description="Requests per minute per authenticated user"
    )
    API_RATE_LIMIT_TENANT_RPM: int = Field(
        default=1200, description="Requests per minute per tenant"
    )
    API_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, description="Rate limit window")

    # Circuit breakers
    CIRCUIT_BREAKER_ENABLED: bool = Field(
        default=False, description="Enable circuit breakers for external providers"
    )
    CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = Field(default=5, description="Failures before opening")
    CIRCUIT_BREAKER_RECOVERY_TIMEOUT: float = Field(
        default=30.0, description="Seconds before half-open"
    )
    CIRCUIT_BREAKER_HALF_OPEN_MAX_CALLS: int = Field(default=1, description="Half-open probe limit")
    CIRCUIT_BREAKER_RETRY_MAX_ATTEMPTS: int = Field(default=3, description="Bounded retry attempts")
    CIRCUIT_BREAKER_RETRY_BASE_DELAY: float = Field(
        default=0.25, description="Retry base delay seconds"
    )

    # OpenTelemetry tracing (disabled by default; external collector at deploy)
    OTEL_ENABLED: bool = Field(default=False, description="Enable OpenTelemetry tracing")
    # Explicit, auditable exception for the one guardrail that cannot be
    # enforced without an external collector. Empty means no waiver.
    OTEL_WAIVER_REASON: str = Field(
        default="",
        description="Non-empty reason required in production when OTEL_ENABLED=false",
    )
    OTEL_SERVICE_NAME: str = Field(default="aiccp-backend", description="OTel service name")
    OTLP_ENDPOINT: str = Field(
        default="", description="OTLP HTTP endpoint (no hardcoded collector)"
    )
    OTEL_EXPORTER_OTLP_PROTOCOL: str = Field(default="http/protobuf", description="OTLP protocol")
    OTEL_TRACES_SAMPLER: str = Field(default="parentbased_traceidratio", description="Sampler name")
    OTEL_TRACES_SAMPLER_ARG: str = Field(default="1.0", description="Sampler argument")
    OTEL_EXPORT_TIMEOUT_MS: int = Field(default=10000, description="OTLP export timeout ms")
    OTEL_EXPORTER_OTLP_HEADERS: str = Field(
        default="", description="Optional OTLP auth headers (secret)"
    )

    # CSP nonce
    CSP_NONCE_ENABLED: bool = Field(default=True, description="Nonce-based CSP for HTML responses")
    CSP_REPORT_ONLY: bool = Field(default=False, description="Deploy CSP in report-only mode")

    # Server
    # Maximum request body size in bytes (defense in depth; uploads additionally
    # capped at MAX_UPLOAD_BYTES in app.services.extraction).
    MAX_REQUEST_BYTES: int = Field(default=11 * 1024 * 1024, description="Max request body bytes")
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # ---- Phase 5: real-time voice ----
    VOICE_ENABLED: bool = Field(default=False, description="Enable voice endpoints")
    VOICE_STT_PROVIDER: str = Field(
        default="disabled", description="STT provider id (disabled by default)"
    )
    VOICE_TTS_PROVIDER: str = Field(
        default="disabled", description="TTS provider id (disabled by default)"
    )
    VOICE_STT_URL: str = Field(
        default="", description="STT provider endpoint (no hardcoded credentials)"
    )
    VOICE_TTS_URL: str = Field(
        default="", description="TTS provider endpoint (no hardcoded credentials)"
    )
    VOICE_STT_MODEL: str = Field(default="", description="STT model identifier")
    VOICE_TTS_MODEL: str = Field(default="", description="TTS model identifier")
    VOICE_TTS_VOICE: str = Field(default="", description="Validated TTS voice identifier")
    VOICE_PROVIDER_API_KEY: str = Field(
        default="",
        description="Optional bearer key for OpenAI-compatible voice providers; empty for "
        "unauthenticated loopback endpoints",
    )
    VOICE_STT_SAMPLE_RATE: int = Field(
        default=16000,
        ge=8000,
        le=48000,
        description="Sample rate of raw PCM16 frames; used to build the WAV sent to STT",
    )
    VOICE_TTS_FORMAT: str = Field(
        default="wav",
        description="Audio container requested from an OpenAI-compatible TTS provider",
    )
    VOICE_MAX_AUDIO_BYTES: int = Field(default=1024 * 1024, ge=1024, le=8 * 1024 * 1024)
    VOICE_MAX_UTTERANCE_SECONDS: int = Field(default=30, ge=5, le=120)
    VOICE_SILENCE_THRESHOLD_MS: int = Field(default=700, ge=100, le=3000)
    VOICE_NO_SPEECH_TIMEOUT_SECONDS: int = Field(default=10, ge=3, le=60)
    VOICE_IDLE_TIMEOUT_SECONDS: int = Field(default=300, ge=30, le=3600)
    VOICE_SESSION_TIMEOUT_SECONDS: int = Field(default=1800, ge=60, le=14400)
    VOICE_TICKET_TTL_SECONDS: int = Field(
        default=30, ge=5, le=120, description="Short-lived voice WebSocket ticket TTL"
    )
    VOICE_STORE_AUDIO: bool = Field(
        default=False, description="Raw audio storage is off by default"
    )
    VOICE_AUDIO_STORAGE_DIR: str = Field(
        default="",
        description="Absolute root for stored raw audio; required when VOICE_STORE_AUDIO=true",
    )
    # R1-C alias: D1 names VOICE_AUDIO_STORAGE_ROOT; both map to the same
    # absolute root. VOICE_AUDIO_STORAGE_DIR remains canonical.
    VOICE_AUDIO_STORAGE_ROOT: str = Field(
        default="",
        description=(
            "Alias for VOICE_AUDIO_STORAGE_DIR (D1); "
            "production requires an absolute path when storing audio"
        ),
    )
    VOICE_TRANSCRIPT_RETENTION_DAYS: int = Field(
        default=30,
        ge=0,
        le=365,
        description="Days of voice transcript/audio data to keep; 0 disables automatic purge",
    )
    CHAT_RETENTION_DAYS: int = Field(
        default=90,
        ge=1,
        le=MAX_RETENTION_DAYS,
        description="Days of non-voice chat messages and conversations to keep before purge",
    )
    OUTBOX_RETENTION_DAYS: int = Field(
        default=30,
        ge=1,
        le=MAX_RETENTION_DAYS,
        description="Days of completed/failed/cancelled resume dispatches to keep before purge",
    )
    # R9-C/G22: content columns are scrubbed (rows kept) after these windows.
    APPROVAL_CONTENT_RETENTION_DAYS: int = Field(
        default=90,
        ge=1,
        le=MAX_RETENTION_DAYS,
        description="Days after which closed approval content columns are scrubbed",
    )
    INTERACTION_CONTENT_RETENTION_DAYS: int = Field(
        default=90,
        ge=1,
        le=MAX_RETENTION_DAYS,
        description="Days after which interaction content columns are scrubbed",
    )
    # Pre-G18 remediation. Default OFF; a verified backup must precede any
    # non-dry-run invocation. No real database is scrubbed by this repository.
    AUDIT_DETAILS_SCRUB_ENABLED: bool = Field(
        default=False, description="Allow the opt-in historical audit details scrub"
    )
    # Global kill switch: no delete and no scrub while true.
    LEGAL_HOLD: bool = Field(default=False, description="Refuse all retention deletes and scrubs")
    RETENTION_WAIVER_REASON: str = Field(
        default="",
        description="Non-empty reason required in production when retention days is 0",
    )
    VOICE_DATA_REGION: str = Field(default="", description="Operator-declared processing region")
    VOICE_PROVIDER_RETENTION_POLICY: str = Field(
        default="", description="Operator-approved provider retention policy"
    )

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() == "production"

    def active_waivers(self) -> dict[str, str]:
        """Guardrails explicitly waived for this production deployment.

        OTEL and retention have waiver mechanisms. Everything else is enforced
        strictly; adding a waiver here must be accompanied by a named setting
        and a test.
        """
        if not self.is_production:
            return {}
        waivers: dict[str, str] = {}
        reason = self.OTEL_WAIVER_REASON.strip()
        if not self.OTEL_ENABLED and reason:
            waivers["OTEL_ENABLED"] = reason
        retention_reason = self.RETENTION_WAIVER_REASON.strip()
        if self.VOICE_TRANSCRIPT_RETENTION_DAYS == 0 and retention_reason:
            waivers["VOICE_TRANSCRIPT_RETENTION_DAYS"] = retention_reason
        return waivers

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def _reject_alg_none(cls, value: str) -> str:
        # "none" would accept unsigned tokens; only HMAC algorithms are allowed.
        if value.lower() not in {"hs256", "hs384", "hs512"}:
            raise ValueError("JWT_ALGORITHM must be one of HS256, HS384, HS512")
        return value.upper()

    @field_validator("EMBEDDING_DIMENSIONS")
    @classmethod
    def _positive_dimensions(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("EMBEDDING_DIMENSIONS must be positive")
        return value

    @field_validator("VOICE_TTS_FORMAT")
    @classmethod
    def _known_audio_container(cls, value: str) -> str:
        allowed = {"wav", "mp3", "opus", "aac", "flac"}
        lowered = value.strip().lower()
        if lowered not in allowed:
            raise ValueError(f"VOICE_TTS_FORMAT must be one of {sorted(allowed)}")
        return lowered

    def voice_audio_root(self) -> str:
        """Effective absolute audio root; D1 name falls back to canonical."""
        return self.VOICE_AUDIO_STORAGE_DIR.strip() or self.VOICE_AUDIO_STORAGE_ROOT.strip()

    @model_validator(mode="after")
    def _production_guardrails(self) -> "Settings":
        """Refuse to start production with development defaults.

        These are the settings that turn a demo into an incident: a guessable
        signing key, wildcard CORS, or debug tracebacks in HTTP responses.
        """
        if not self.is_production:
            return self

        # The migration/test hatch must never be active in a production process.
        if os.environ.get("HELIX_ALLOW_DEV_TENANT_SECRET", "").strip() == "1":
            raise ValueError(
                "HELIX_ALLOW_DEV_TENANT_SECRET=1 is rejected when ENVIRONMENT=production"
            )

        if self.SECRET_KEY.strip().lower() in PLACEHOLDER_SECRETS:
            raise ValueError(
                "SECRET_KEY is a placeholder; set a unique value before running in production"
            )
        if len(self.SECRET_KEY) < MIN_SECRET_LENGTH:
            raise ValueError(
                f"SECRET_KEY must be at least {MIN_SECRET_LENGTH} characters in production"
            )
        if "*" in self.BACKEND_CORS_ORIGINS:
            raise ValueError("BACKEND_CORS_ORIGINS must not contain '*' in production")
        if self.DEBUG:
            raise ValueError("DEBUG must be false in production")

        # Login throttling security: the account throttle keys are HMAC digests,
        # so an unset or guessable secret degrades brute-force protection to
        # whatever an attacker can brute-force offline.
        throttle_secret = self.THROTTLE_ACCOUNT_KEY_SECRET.strip()
        if not throttle_secret:
            raise ValueError(
                "THROTTLE_ACCOUNT_KEY_SECRET must be set in production; "
                "without it the dev fallback secret is used for HMAC account keys"
            )
        if throttle_secret.lower() in PLACEHOLDER_SECRETS:
            raise ValueError(
                "THROTTLE_ACCOUNT_KEY_SECRET is a placeholder; "
                "set a unique value before running in production"
            )
        if len(throttle_secret) < MIN_SECRET_LENGTH:
            raise ValueError(
                f"THROTTLE_ACCOUNT_KEY_SECRET must be at least {MIN_SECRET_LENGTH} "
                "characters in production"
            )

        # Tenant-authentication HMAC key: the dev default is public, so it must
        # be replaced in production or an attacker could mint arbitrary tenant
        # tokens and defeat the database verification boundary.
        tc_secret = self.TENANT_CONTEXT_HMAC_SECRET.strip()
        if not tc_secret:
            raise ValueError(
                "refusing to install the public dev tenant HMAC secret in production: "
                "TENANT_CONTEXT_HMAC_SECRET must be set; generate one with "
                "`openssl rand -hex 32`"
            )
        try:
            if len(bytes.fromhex(tc_secret)) < 32:
                raise ValueError
        except ValueError as exc:
            raise ValueError(
                "TENANT_CONTEXT_HMAC_SECRET must be a hex-encoded key of at "
                "least 32 bytes in production"
            ) from exc
        if tc_secret.lower() == DEV_TENANT_CONTEXT_HMAC_SECRET_HEX:
            raise ValueError(
                "TENANT_CONTEXT_HMAC_SECRET is the public development key; generate a "
                "fresh one with `openssl rand -hex 32` before running in production"
            )

        # Voice must not be enabled in production with disabled providers or
        # without an explicit data-handling policy.
        if self.VOICE_ENABLED:
            if self.VOICE_STT_PROVIDER in {"", "disabled"} or self.VOICE_TTS_PROVIDER in {
                "",
                "disabled",
            }:
                raise ValueError("VOICE_ENABLED requires configured STT and TTS providers")
            if not self.VOICE_DATA_REGION or not self.VOICE_PROVIDER_RETENTION_POLICY:
                raise ValueError(
                    "VOICE_ENABLED requires VOICE_DATA_REGION and VOICE_PROVIDER_RETENTION_POLICY"
                )
            if not self.VOICE_STT_URL.startswith("https://") or not self.VOICE_TTS_URL.startswith(
                "https://"
            ):
                raise ValueError("production voice providers must use HTTPS endpoints")

        # A localhost Redis URL cannot serve a networked deployment; it points
        # at the app container's own loopback where no Redis listens.
        host = urlparse(self.REDIS_URL).hostname or ""
        if host in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError(
                f"REDIS_URL points at {host!r}, which is unreachable in a "
                "production deployment; use the Redis service host"
            )

        # fail_open turns a Redis outage into unthrottled logins; production
        # must deny service instead of silently disabling brute-force protection.
        if self.THROTTLE_REDIS_FAILURE_POLICY == "fail_open":
            raise ValueError(
                "THROTTLE_REDIS_FAILURE_POLICY must not be 'fail_open' in production; "
                "a Redis outage must not disable login throttling"
            )

        # Production database connection must be explicitly provided; the
        # localhost + postgres:postgres development default is NOT acceptable.
        db_url = self.DATABASE_URL.strip()
        if not db_url:
            raise ValueError(
                "DATABASE_URL must be set in production; no usable default is provided"
            )
        if db_url == _DEFAULT_DATABASE_URL or "postgres:postgres@" in db_url:
            raise ValueError(
                "DATABASE_URL uses a placeholder/default credential in production; "
                "provide real database credentials"
            )
        # A database pointing at loopback cannot serve a networked deployment.
        db_host = (urlparse(db_url).hostname or "").lower()
        if db_host in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError(
                f"DATABASE_URL points at {db_host!r}, which is unreachable in a "
                "production deployment; use the database service host"
            )

        # G13: a padded placeholder passes the length checks above, so scan
        # every secret/credential-bearing field for template markers.
        for field in CREDENTIAL_FIELDS:
            value = str(getattr(self, field) or "").strip()
            if any(marker in value.lower() for marker in PLACEHOLDER_MARKERS):
                raise ValueError(
                    f"{field} still contains a placeholder value; set a real value "
                    "before running in production"
                )
        if not self.REDIS_URL.strip():
            raise ValueError("REDIS_URL must be set in production")

        # G6: general-purpose rate limiting is part of the production control
        # set, not an optional demo feature. A fail-open policy would turn a
        # Redis outage into an unthrottled API, so both are mandatory.
        if not self.API_RATE_LIMIT_ENABLED:
            raise ValueError("API_RATE_LIMIT_ENABLED must be true in production")
        if self.API_RATE_LIMIT_FAILURE_POLICY != "fail_closed":
            raise ValueError("API_RATE_LIMIT_FAILURE_POLICY must be 'fail_closed' in production")

        # Circuit breakers bound retries and shed load from failing providers.
        if not self.CIRCUIT_BREAKER_ENABLED:
            raise ValueError("CIRCUIT_BREAKER_ENABLED must be true in production")

        # /metrics exposes operational data. When it is exposed, authentication
        # cannot be switched off and the token cannot be empty.
        if self.METRICS_ENABLED:
            if not self.METRICS_REQUIRE_AUTH:
                raise ValueError(
                    "METRICS_REQUIRE_AUTH must be true when /metrics is exposed in production"
                )
            if not self.METRICS_AUTH_TOKEN.strip():
                raise ValueError(
                    "METRICS_AUTH_TOKEN must be set when /metrics is exposed in production"
                )

        # OTEL needs an external collector. A deployment that cannot provide
        # one must record a non-empty reason instead of silently disabling it.
        if self.OTEL_ENABLED:
            if self.OTEL_WAIVER_REASON.strip():
                raise ValueError("OTEL_WAIVER_REASON must be empty when OTEL_ENABLED=true")
        elif not self.OTEL_WAIVER_REASON.strip():
            raise ValueError(
                "OTEL_ENABLED=false requires a non-empty OTEL_WAIVER_REASON in production"
            )

        # Retention: 0 disables automatic purge. A deployment that cannot run
        # the purge job must record an auditable reason; a running purge must
        # not carry a stale waiver.
        retention_reason = self.RETENTION_WAIVER_REASON.strip()
        if self.VOICE_TRANSCRIPT_RETENTION_DAYS == 0:
            if not retention_reason:
                raise ValueError(
                    "VOICE_TRANSCRIPT_RETENTION_DAYS=0 requires a non-empty "
                    "RETENTION_WAIVER_REASON in production"
                )
        elif retention_reason:
            raise ValueError(
                "RETENTION_WAIVER_REASON must be empty when VOICE_TRANSCRIPT_RETENTION_DAYS > 0"
            )

        # G16: non-voice chat messages and conversations are NOT purged by the
        # voice-retention job (only channel=='voice' OR is_transcribed). The
        # separate chat purge is implemented in app.services.retention under
        # the same advisory lock and per-tenant RLS; CHAT_RETENTION_DAYS bounds it.
        if self.CHAT_RETENTION_DAYS < 1 or self.CHAT_RETENTION_DAYS > MAX_RETENTION_DAYS:
            raise ValueError("CHAT_RETENTION_DAYS must be >= 1 and <= MAX_RETENTION_DAYS")

        # R3/G17: outbox retention for resume_dispatches (COMPLETED/FAILED/CANCELLED)
        if self.OUTBOX_RETENTION_DAYS < 1 or self.OUTBOX_RETENTION_DAYS > MAX_RETENTION_DAYS:
            raise ValueError("OUTBOX_RETENTION_DAYS must be >= 1 and <= MAX_RETENTION_DAYS")
        # R9-C/G22: both content windows are always bounded (ge=1 in Field too).
        for name in ("APPROVAL_CONTENT_RETENTION_DAYS", "INTERACTION_CONTENT_RETENTION_DAYS"):
            value = getattr(self, name)
            if value < 1 or value > MAX_RETENTION_DAYS:
                raise ValueError(f"{name} must be >= 1 and <= MAX_RETENTION_DAYS")

        if self.VOICE_STORE_AUDIO:
            root = self.voice_audio_root()
            if not os.path.isabs(root):
                raise ValueError(
                    "VOICE_STORE_AUDIO=true requires an absolute VOICE_AUDIO_STORAGE_DIR "
                    "(or VOICE_AUDIO_STORAGE_ROOT) in production"
                )

        # E1 / G15-style guardrail: an OpenAI-compatible voice provider is a
        # remote endpoint that carries a bearer credential.  In production a
        # configured OpenAI provider must therefore carry a non-placeholder
        # VOICE_PROVIDER_API_KEY; an empty key means the operator intends the
        # endpoint to terminate auth itself (mTLS / gateway), and that intent
        # is rejected here so it cannot ship silently.  The http-family
        # adapters already require the operator-supplied URL/model and are
        # gated the same way through CREDENTIAL_FIELDS placeholder scanning.
        for provider, key_field in (
            ("STT", "VOICE_PROVIDER_API_KEY"),
            ("TTS", "VOICE_PROVIDER_API_KEY"),
        ):
            if (
                self.VOICE_ENABLED
                and getattr(self, f"VOICE_{provider}_PROVIDER").lower() == "openai"
            ):
                key = getattr(self, key_field, "").strip()
                if not key:
                    raise ValueError(
                        f"VOICE_{provider}_PROVIDER=openai in production requires "
                        "a non-empty VOICE_PROVIDER_API_KEY; if the endpoint terminates "
                        "authentication itself (mTLS / gateway), record that in "
                        "VOICE_PROVIDER_RETENTION_POLICY and set a token"
                    )
                if any(marker in key.lower() for marker in PLACEHOLDER_MARKERS):
                    raise ValueError(
                        f"VOICE_{provider}_PROVIDER=openai VOICE_PROVIDER_API_KEY still "
                        "contains a placeholder value; set a real key before production"
                    )
        return self


def log_active_waivers(settings: Settings, emit: Callable[[str], None] = print) -> None:
    """Emit one startup line per active production waiver (G6)."""
    if settings.LEGAL_HOLD:
        emit(
            "[startup] LEGAL_HOLD=true — ALL retention deletes and content "
            "scrubs are REFUSED; run rows are written with status 'held'"
        )
    for guardrail, reason in settings.active_waivers().items():
        emit(f"[startup] guardrail waiver {guardrail}: {reason}")


settings = Settings()

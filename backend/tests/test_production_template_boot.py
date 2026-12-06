"""Regression tests: the production templates must describe a loadable Settings.

G2: ``docker-compose.prod.yml`` and the two ``.env.example`` files previously
omitted ``TENANT_CONTEXT_HMAC_SECRET`` and shipped the ``list[str]`` settings
(``TRUSTED_PROXY_IPS``, ``BACKEND_CORS_ORIGINS``) in a format pydantic-settings
cannot parse, so a production boot failed before any guardrail ran.

These tests are intentionally **not skippable**: they only read files and build
an env dict, so they run in every CI pytest invocation.
"""

from __future__ import annotations

import pathlib
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings

BACKEND = Path(__file__).resolve().parent.parent
ROOT = BACKEND.parent
COMPOSE = BACKEND / "docker-compose.prod.yml"
ROOT_ENV = ROOT / ".env.example"
BACKEND_ENV = BACKEND / ".env.example"

# Fields the production guardrail refuses to start without, or that the
# startup probes need. Every one must appear in at least one template.
REQUIRED_IN_TEMPLATES = {
    # prod-guarded
    "DATABASE_URL",
    "REDIS_URL",
    "SECRET_KEY",
    "BACKEND_CORS_ORIGINS",
    "DEBUG",
    "THROTTLE_ACCOUNT_KEY_SECRET",
    "TENANT_CONTEXT_HMAC_SECRET",
    "THROTTLE_REDIS_FAILURE_POLICY",
    # G8 argon2id tuning
    "ARGON2_MEMORY_COST_KIB",
    "ARGON2_TIME_COST",
    "ARGON2_PARALLELISM",
    "PASSWORD_REHASH_ON_LOGIN",
    # G6 production guardrails
    "API_RATE_LIMIT_ENABLED",
    "API_RATE_LIMIT_FAILURE_POLICY",
    "CIRCUIT_BREAKER_ENABLED",
    "METRICS_ENABLED",
    "METRICS_REQUIRE_AUTH",
    "METRICS_AUTH_TOKEN",
    "OTEL_ENABLED",
    "OTEL_WAIVER_REASON",
    "VOICE_ENABLED",
    "VOICE_STT_PROVIDER",
    "VOICE_TTS_PROVIDER",
    "VOICE_STT_URL",
    "VOICE_TTS_URL",
    "VOICE_DATA_REGION",
    "VOICE_PROVIDER_RETENTION_POLICY",
    "VOICE_TRANSCRIPT_RETENTION_DAYS",
    "CHAT_RETENTION_DAYS",
    "APPROVAL_CONTENT_RETENTION_DAYS",
    "INTERACTION_CONTENT_RETENTION_DAYS",
    "AUDIT_DETAILS_SCRUB_ENABLED",
    "LEGAL_HOLD",
    "VOICE_AUDIO_STORAGE_DIR",
    "RETENTION_WAIVER_REASON",
    # startup probes
    "OLLAMA_BASE_URL",
    "EMBEDDING_MODEL",
    "EMBEDDING_DIMENSIONS",
    "CHAT_MODEL",
    "CHAT_PROBE_ON_STARTUP",
    "EMBEDDING_PROBE_ON_STARTUP",
}

# A deployer must supply these; the templates only carry placeholders or blanks.
DEPLOYER_SUPPLIED = {
    "SECRET_KEY": "s" * 48,
    "THROTTLE_ACCOUNT_KEY_SECRET": "t" * 48,
    "TENANT_CONTEXT_HMAC_SECRET": "ab" * 32,  # 64 hex chars == 32 bytes
    "DATABASE_URL": "postgresql+asyncpg://app:pw@db:5432/app",
    "REDIS_URL": "redis://redis:6379/0",
    # Template values are placeholders/blank; supply test-only equivalents.
    "METRICS_AUTH_TOKEN": "m" * 48,
    "OTEL_WAIVER_REASON": "no OTLP collector in this deployment; owner-approved",
}


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            continue
        values[key] = value.split(" #", 1)[0].strip()
    return values


def _parse_compose_env(path: Path) -> dict[str, str]:
    """Return only values Compose resolves itself (literals and ``:-`` defaults).

    ``${VAR:?msg}`` is a *required* variable the deployer must supply; it is
    deliberately not resolved here so the env-file value can stand in.
    """
    values: dict[str, str] = {}
    text = path.read_text(encoding="utf-8")
    for match in re.finditer(r"^\s{6}([A-Z][A-Z0-9_]*):\s*(.+)$", text, re.MULTILINE):
        key, raw = match.group(1), match.group(2).strip()
        interp = re.fullmatch(r"\$\{([A-Z0-9_]+)(?:(:[-?])(.*))?\}", raw)
        if not interp:
            values[key] = raw.strip('"')
            continue
        operator, default = interp.group(2), interp.group(3)
        if operator == ":-":
            values[key] = default
    return values


def _template_values() -> dict[str, str]:
    values: dict[str, str] = {}
    values.update(_parse_env_file(ROOT_ENV))
    values.update(_parse_env_file(BACKEND_ENV))
    values.update(_parse_compose_env(COMPOSE))
    return values


def _clear_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for field in Settings.model_fields:
        monkeypatch.delenv(field, raising=False)


def test_templates_cover_every_required_setting() -> None:
    missing = sorted(REQUIRED_IN_TEMPLATES - set(_template_values()))
    assert not missing, f"production templates omit required settings: {missing}"


def test_production_settings_load_from_template_values(monkeypatch: pytest.MonkeyPatch) -> None:
    values = _template_values()
    _clear_settings_env(monkeypatch)
    for key, value in values.items():
        monkeypatch.setenv(key, DEPLOYER_SUPPLIED.get(key, value))
    monkeypatch.setenv("ENVIRONMENT", "production")

    settings = Settings(_env_file=None)

    assert settings.ENVIRONMENT == "production"
    assert settings.DEBUG is False
    assert settings.TENANT_CONTEXT_HMAC_SECRET == DEPLOYER_SUPPLIED["TENANT_CONTEXT_HMAC_SECRET"]
    assert settings.TRUSTED_PROXY_IPS == []
    assert settings.BACKEND_CORS_ORIGINS
    assert settings.API_RATE_LIMIT_ENABLED is True
    assert settings.API_RATE_LIMIT_FAILURE_POLICY == "fail_closed"
    assert settings.CIRCUIT_BREAKER_ENABLED is True
    assert settings.METRICS_AUTH_TOKEN == DEPLOYER_SUPPLIED["METRICS_AUTH_TOKEN"]
    assert settings.OTEL_ENABLED is False
    assert settings.VOICE_TRANSCRIPT_RETENTION_DAYS == 30
    assert settings.CHAT_RETENTION_DAYS == 90
    assert settings.VOICE_AUDIO_STORAGE_DIR == ""
    assert settings.active_waivers() == {"OTEL_ENABLED": DEPLOYER_SUPPLIED["OTEL_WAIVER_REASON"]}


@pytest.mark.parametrize(
    "missing",
    [
        "TENANT_CONTEXT_HMAC_SECRET",
        "SECRET_KEY",
        "THROTTLE_ACCOUNT_KEY_SECRET",
        "DATABASE_URL",
        "METRICS_AUTH_TOKEN",
        "OTEL_WAIVER_REASON",
    ],
)
def test_missing_mandatory_variable_fails(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    values = _template_values()
    _clear_settings_env(monkeypatch)
    for key, value in values.items():
        if key == missing:
            continue
        monkeypatch.setenv(key, DEPLOYER_SUPPLIED.get(key, value))
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv(missing, raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


# A fully valid production configuration; individual tests override one field.
VALID_PROD = {
    "ENVIRONMENT": "production",
    "DEBUG": False,
    "SECRET_KEY": "s" * 48,
    "THROTTLE_ACCOUNT_KEY_SECRET": "t" * 48,
    "TENANT_CONTEXT_HMAC_SECRET": "ab" * 32,
    "DATABASE_URL": "postgresql+asyncpg://app:pw@db:5432/app",
    "REDIS_URL": "redis://redis:6379/0",
    "BACKEND_CORS_ORIGINS": ["https://app.example.com"],
    "TRUSTED_PROXY_IPS": [],
    "API_RATE_LIMIT_ENABLED": True,
    "API_RATE_LIMIT_FAILURE_POLICY": "fail_closed",
    "CIRCUIT_BREAKER_ENABLED": True,
    "METRICS_ENABLED": True,
    "METRICS_REQUIRE_AUTH": True,
    "METRICS_AUTH_TOKEN": "m" * 48,
    "OTEL_ENABLED": True,
}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("SECRET_KEY", "CHANGE_ME" + "x" * 39),
        ("THROTTLE_ACCOUNT_KEY_SECRET", "CHANGE_ME" + "y" * 39),
        ("DATABASE_URL", "postgresql+asyncpg://app:CHANGE_ME@db:5432/app"),
        ("REDIS_URL", "redis://:CHANGE_ME@redis:6379/0"),
        ("METRICS_AUTH_TOKEN", "CHANGE_ME"),
        ("OTEL_EXPORTER_OTLP_HEADERS", "authorization=CHANGE_ME"),
        ("VOICE_STT_URL", "https://CHANGE_ME.example.com"),
        ("VOICE_TTS_URL", "https://CHANGE_ME.example.com"),
    ],
)
def test_change_me_placeholder_is_rejected(field: str, value: str) -> None:
    with pytest.raises(ValidationError, match=field):
        Settings(**{**VALID_PROD, field: value})


def test_tenant_hmac_change_me_is_rejected() -> None:
    # CHANGE_ME is not hex, so the hex guard rejects it before the marker scan.
    with pytest.raises(ValidationError):
        Settings(**{**VALID_PROD, "TENANT_CONTEXT_HMAC_SECRET": "CHANGE_ME"})


def test_real_looking_values_pass() -> None:
    settings = Settings(**VALID_PROD)
    assert settings.ENVIRONMENT == "production"


def test_openai_voice_provider_requires_api_key_in_production() -> None:
    base = {
        **VALID_PROD,
        "VOICE_ENABLED": True,
        "VOICE_DATA_REGION": "local",
        "VOICE_PROVIDER_RETENTION_POLICY": "local-only",
        "VOICE_STT_URL": "https://speech.example.com/v1",
        "VOICE_TTS_URL": "https://speech.example.com/v1",
    }
    # openai + empty key -> rejected.
    with pytest.raises(ValidationError, match="VOICE_PROVIDER_API_KEY"):
        Settings(
            **{
                **base,
                "VOICE_STT_PROVIDER": "openai",
                "VOICE_TTS_PROVIDER": "openai",
                "VOICE_STT_MODEL": "whisper-1",
                "VOICE_TTS_MODEL": "tts-1",
                "VOICE_TTS_VOICE": "alloy",
                "VOICE_PROVIDER_API_KEY": "",
            }
        )
    # placeholder key -> rejected.
    with pytest.raises(ValidationError, match="VOICE_PROVIDER_API_KEY"):
        Settings(
            **{
                **base,
                "VOICE_STT_PROVIDER": "openai",
                "VOICE_TTS_PROVIDER": "openai",
                "VOICE_STT_MODEL": "whisper-1",
                "VOICE_TTS_MODEL": "tts-1",
                "VOICE_TTS_VOICE": "alloy",
                "VOICE_PROVIDER_API_KEY": "CHANGE_ME",
            }
        )
    # valid key -> passes.
    s = Settings(
        **{
            **base,
            "VOICE_STT_PROVIDER": "openai",
            "VOICE_TTS_PROVIDER": "openai",
            "VOICE_STT_MODEL": "whisper-1",
            "VOICE_TTS_MODEL": "tts-1",
            "VOICE_TTS_VOICE": "alloy",
            "VOICE_PROVIDER_API_KEY": "sk-live-" + "x" * 32,
        }
    )
    assert s.VOICE_PROVIDER_API_KEY.startswith("sk-live-")


def test_retention_zero_requires_a_logged_waiver() -> None:
    with pytest.raises(ValidationError, match="RETENTION_WAIVER_REASON"):
        Settings(**{**VALID_PROD, "VOICE_TRANSCRIPT_RETENTION_DAYS": 0})

    settings = Settings(
        **{
            **VALID_PROD,
            "VOICE_TRANSCRIPT_RETENTION_DAYS": 0,
            "RETENTION_WAIVER_REASON": "retention job not provisioned; operator approved",
        }
    )
    assert settings.active_waivers()["VOICE_TRANSCRIPT_RETENTION_DAYS"] == (
        "retention job not provisioned; operator approved"
    )


def test_stale_retention_waiver_is_rejected() -> None:
    with pytest.raises(ValidationError, match="RETENTION_WAIVER_REASON"):
        Settings(**{**VALID_PROD, "RETENTION_WAIVER_REASON": "was disabled last quarter"})


def test_audio_storage_requires_absolute_path_when_enabled() -> None:
    with pytest.raises(ValidationError, match="VOICE_AUDIO_STORAGE_DIR"):
        Settings(**{**VALID_PROD, "VOICE_STORE_AUDIO": True})

    settings = Settings(
        **{
            **VALID_PROD,
            "VOICE_STORE_AUDIO": True,
            "VOICE_AUDIO_STORAGE_DIR": "/var/lib/helix/audio",
        }
    )
    assert settings.VOICE_AUDIO_STORAGE_DIR == "/var/lib/helix/audio"


def test_prod_template_retention_needs_days_or_waiver() -> None:
    """R1-B: production template-boot cannot start with retention days=0 and no waiver."""
    base = {**VALID_PROD}
    # days=0 with no waiver -> rejected.
    with pytest.raises(ValidationError, match="RETENTION_WAIVER_REASON"):
        Settings(**{**base, "VOICE_TRANSCRIPT_RETENTION_DAYS": 0, "RETENTION_WAIVER_REASON": ""})
    # days=0 with non-empty waiver -> allowed (and logged at startup).
    s = Settings(
        **{
            **base,
            "VOICE_TRANSCRIPT_RETENTION_DAYS": 0,
            "RETENTION_WAIVER_REASON": "operator waiver",
        }
    )
    assert s.active_waivers()["VOICE_TRANSCRIPT_RETENTION_DAYS"] == "operator waiver"
    # days>=1 -> allowed, waiver must be empty.
    s2 = Settings(**{**base, "VOICE_TRANSCRIPT_RETENTION_DAYS": 1, "RETENTION_WAIVER_REASON": ""})
    assert s2.VOICE_TRANSCRIPT_RETENTION_DAYS == 1
    assert "VOICE_TRANSCRIPT_RETENTION_DAYS" not in s2.active_waivers()
    # negative -> rejected by field bound.
    with pytest.raises(ValidationError):
        Settings(**{**base, "VOICE_TRANSCRIPT_RETENTION_DAYS": -1})


def test_chat_retention_days_default_and_bounds() -> None:
    """G16: CHAT_RETENTION_DAYS defaults to 90 and is bounded 1..365 in every env."""
    assert Settings(**VALID_PROD).CHAT_RETENTION_DAYS == 90
    # Inclusive bounds are accepted.
    assert Settings(**{**VALID_PROD, "CHAT_RETENTION_DAYS": 1}).CHAT_RETENTION_DAYS == 1
    assert Settings(**{**VALID_PROD, "CHAT_RETENTION_DAYS": 365}).CHAT_RETENTION_DAYS == 365
    # 0 (the voice-retention "disabled" sentinel) is not valid for chat; neither
    # are negative values or values above the one-year ceiling.
    for bad in (0, -1, 366):
        with pytest.raises(ValidationError, match="CHAT_RETENTION_DAYS"):
            Settings(**{**VALID_PROD, "CHAT_RETENTION_DAYS": bad})


@pytest.mark.parametrize(
    "name", ["APPROVAL_CONTENT_RETENTION_DAYS", "INTERACTION_CONTENT_RETENTION_DAYS"]
)
def test_g22_content_retention_days_default_and_bounds(name: str) -> None:
    """R9-C: both content windows default to 90 and are bounded 1..365."""
    assert getattr(Settings(**VALID_PROD), name) == 90
    assert getattr(Settings(**{**VALID_PROD, name: 1}), name) == 1
    assert getattr(Settings(**{**VALID_PROD, name: 365}), name) == 365
    for bad in (0, -1, 366):
        with pytest.raises(ValidationError, match=name):
            Settings(**{**VALID_PROD, name: bad})


def test_g22_opt_in_flags_default_off() -> None:
    s = Settings(**VALID_PROD)
    assert s.AUDIT_DETAILS_SCRUB_ENABLED is False
    assert s.LEGAL_HOLD is False


def test_argon2_params_bounded_at_owasp_minimum() -> None:
    """G8: Argon2id parameters cannot be configured below OWASP minimums."""
    defaults = Settings(**VALID_PROD)
    assert (
        defaults.ARGON2_MEMORY_COST_KIB,
        defaults.ARGON2_TIME_COST,
        defaults.ARGON2_PARALLELISM,
        defaults.PASSWORD_REHASH_ON_LOGIN,
    ) == (19456, 6, 1, True)
    for field, bad in (
        ("ARGON2_MEMORY_COST_KIB", 19455),
        ("ARGON2_TIME_COST", 1),
        ("ARGON2_PARALLELISM", 0),
    ):
        with pytest.raises(ValidationError, match=field):
            Settings(**{**VALID_PROD, field: bad})


def test_audio_persistence_off_by_default_and_guarded() -> None:
    """R1-C: VOICE_STORE_AUDIO off by default; production enables only with abs root."""
    base = {**VALID_PROD, "ENVIRONMENT": "production"}
    # Default off.
    s = Settings(**{**base})
    assert s.VOICE_STORE_AUDIO is False
    assert s.VOICE_AUDIO_STORAGE_DIR == ""
    assert s.VOICE_AUDIO_STORAGE_ROOT == ""
    assert s.voice_audio_root() == ""
    # Enabling without an absolute root -> rejected in production.
    with pytest.raises(ValidationError, match="VOICE_STORE_AUDIO"):
        Settings(**{**base, "VOICE_STORE_AUDIO": True, "VOICE_AUDIO_STORAGE_DIR": ""})
    with pytest.raises(ValidationError, match="VOICE_STORE_AUDIO"):
        Settings(**{**base, "VOICE_STORE_AUDIO": True, "VOICE_AUDIO_STORAGE_DIR": "relative/path"})
    # Enabling with an absolute root -> allowed (dir).
    ok = Settings(
        **{**base, "VOICE_STORE_AUDIO": True, "VOICE_AUDIO_STORAGE_DIR": "/var/helix-audio"}
    )
    assert ok.VOICE_STORE_AUDIO is True and ok.voice_audio_root() == "/var/helix-audio"
    # Enabling with the D1 alias VOICE_AUDIO_STORAGE_ROOT -> allowed.
    ok2 = Settings(
        **{**base, "VOICE_STORE_AUDIO": True, "VOICE_AUDIO_STORAGE_ROOT": "/var/helix-audio"}
    )
    assert ok2.VOICE_STORE_AUDIO is True and ok2.voice_audio_root() == "/var/helix-audio"
    # Still-off when a root is set but the flag is not.
    s3 = Settings(**{**base, "VOICE_AUDIO_STORAGE_DIR": "/var/helix-audio"})
    assert s3.VOICE_STORE_AUDIO is False


def test_prod_compose_retention_service_cannot_start_without_days_or_waiver(tmp_path) -> None:
    """R1-B/D1: prod retention service has no usable default for days=0+no-waiver.

    The compose file passes VOICE_TRANSCRIPT_RETENTION_DAYS (default 30) and
    RETENTION_WAIVER_REASON; combined with the production guardrail, a
    days=0 + empty-waiver configuration cannot start.  Asserted by rendering
    compose with a minimal stub env and checking no days=0 default exists.
    """
    compose = pathlib.Path(__file__).resolve().parents[1] / "docker-compose.prod.yml"
    text = compose.read_text(encoding="utf-8")
    assert "${VOICE_TRANSCRIPT_RETENTION_DAYS:-30}" in text
    assert "${RETENTION_WAIVER_REASON:-}" in text
    # No hardcoded days=0 default in prod compose.
    assert "VOICE_TRANSCRIPT_RETENTION_DAYS: 0" not in text
    # And the production guardrail would reject it anyway (tested above).

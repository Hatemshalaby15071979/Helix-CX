"""F2: production/smoke compose network separation is a testable design invariant.

`docker compose config` resolves interpolation without needing a running daemon
or real credentials. All values passed here are inert test doubles; no secret is
read from the environment or printed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent

STUB_ENV = {
    "POSTGRES_USER": "stub",
    "POSTGRES_PASSWORD": "stub",
    "POSTGRES_DB": "stub",
    "DATABASE_URL": "postgresql+asyncpg://stub:stub@db:5432/stub",
    "SECRET_KEY": "stub-thirty-two-characters-minimum",
    "THROTTLE_ACCOUNT_KEY_SECRET": "stub-thirty-two-characters-minimum",
    "TENANT_CONTEXT_HMAC_SECRET": "stub",
    "REDIS_URL": "redis://:stub@redis:6379/0",
    "REDIS_PASSWORD": "stub",
    "METRICS_AUTH_TOKEN": "stub",
    "BACKEND_CORS_ORIGINS": '["https://example.invalid"]',
}


def _config(compose_file: str) -> dict:
    exe = shutil.which("docker")
    assert exe, "docker compose is required for this compose-config test"
    env = {**os.environ, **STUB_ENV}
    result = subprocess.run(
        [
            exe,
            "compose",
            "--profile",
            "ollama",
            "-f",
            str(BACKEND / compose_file),
            "config",
            "--format",
            "json",
        ],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_prod_internal_and_egress_networks_are_distinct():
    cfg = _config("docker-compose.prod.yml")
    networks = cfg["networks"]
    assert networks["ecc-network"]["internal"] is True
    assert networks["ecc-egress"].get("internal", False) is False


def test_prod_only_api_has_egress():
    cfg = _config("docker-compose.prod.yml")
    nets = {name: set(s["networks"]) for name, s in cfg["services"].items()}
    assert "ecc-egress" in nets["api"]
    # DB and Redis must never be able to initiate outbound provider traffic.
    for name in ("db", "redis", "retention", "ollama"):
        assert "ecc-egress" not in nets[name], f"{name} must stay internal-only"
    for name in ("db", "redis", "retention", "ollama", "api"):
        assert "ecc-network" in nets[name]


def test_prod_provider_addresses_are_configurable():
    cfg = _config("docker-compose.prod.yml")
    api = cfg["services"]["api"]
    # Interpolation is resolved in `config`; check the raw template for the
    # configurable variable names and the resolved output for the mapping.
    raw = (BACKEND / "docker-compose.prod.yml").read_text()
    assert "${ONPREM_SPEECH_HOSTNAME" in raw and "${ONPREM_SPEECH_HOST_IP" in raw
    assert "${ONPREM_OLLAMA_HOSTNAME" in raw and "${ONPREM_OLLAMA_HOST_IP" in raw
    assert "${OLLAMA_BASE_URL" in raw and "${VOICE_STT_URL" in raw
    assert any("host.docker.internal" in h for h in api.get("extra_hosts", []))


def test_smoke_stack_uses_the_same_split():
    cfg = _config("docker-compose.smoke.yml")
    nets = {name: set(s["networks"]) for name, s in cfg["services"].items()}
    assert "ecc-egress" in nets["api"]
    for name in ("db", "redis", "retention", "stub-ollama", "migrate"):
        assert "ecc-egress" not in nets[name], f"{name} must stay internal-only"
    assert nets["egress-probe"] == {"ecc-egress"}


@pytest.mark.parametrize("compose_file", ["docker-compose.prod.yml", "docker-compose.smoke.yml"])
def test_every_service_declares_networks_explicitly(compose_file):
    cfg = _config(compose_file)
    for name, service in cfg["services"].items():
        # No default-network escape: every service declares where it attaches.
        assert service.get("networks"), name
        assert "default" not in service["networks"], name

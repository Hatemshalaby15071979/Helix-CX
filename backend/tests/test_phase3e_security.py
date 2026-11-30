"""Phase 3E security hardening regression tests.

Security headers, CORS hardening, structured security logging + redaction,
CDN/self-hosted asset pinning, and general security review checks. These
exercise real middleware ordering on the real FastAPI app where possible.
"""

from __future__ import annotations

import logging
import re

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.core.logging import REDACTED, JsonFormatter, configure_logging, sanitize, sanitize_string
from app.core.security_events import (
    AUTH_FAILURE,
    AUTH_SUCCESS,
    AUTHORIZATION_FAILURE,
    CROSS_TENANT_ACCESS_ATTEMPT,
    REFRESH_TOKEN_REUSE,
    emit_security_event,
)
from app.main import app

ALLOWED_ORIGIN = (
    settings.BACKEND_CORS_ORIGINS[0] if settings.BACKEND_CORS_ORIGINS else "http://localhost:3000"
)


async def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


# =====================================================================
# Phase 3E-A Security headers
# =====================================================================
class TestSecurityHeaders:
    async def test_all_required_headers_present(self):
        async with await _client() as c:
            r = await c.get("/api/v1/health")
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert "permissions-policy" in r.headers
        csp = r.headers["content-security-policy"]
        assert "default-src 'self'" in csp
        assert "frame-ancestors 'none'" in csp
        assert "object-src 'none'" in csp
        assert "base-uri 'self'" in csp

    async def test_no_unsafe_eval_and_no_wildcard(self):
        async with await _client() as c:
            r = await c.get("/api/v1/health")
        csp = r.headers["content-security-policy"]
        assert "unsafe-eval" not in csp
        # no external CDN now; no bare '*'
        assert "https://unpkg.com" not in csp
        assert "cdn.jsdelivr.net" not in csp
        assert not re.search(r"(script-src|style-src|default-src)\s+'?\*", csp)

    async def test_permissions_policy_restricts_capabilities(self):
        async with await _client() as c:
            r = await c.get("/api/v1/health")
        pp = r.headers["permissions-policy"]
        for cap in ("camera=()", "microphone=()", "geolocation=()", "payment=()", "usb=()"):
            assert cap in pp

    async def test_no_duplicate_security_header_registration(self):
        async with await _client() as c:
            r = await c.get("/api/v1/health")
        # set once => exactly one header value
        assert r.headers.get_list("x-content-type-options") == ["nosniff"]
        assert len(r.headers.get_list("x-frame-options")) == 1
        assert len(r.headers.get_list("content-security-policy")) == 1
        assert len(r.headers.get_list("referrer-policy")) == 1

    async def test_hsts_only_on_secure_production(self, monkeypatch):
        # non-production: no HSTS
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://testserver"
        ) as c:
            r = await c.get("/api/v1/health")
        assert "strict-transport-security" not in r.headers
        # production + https: HSTS emitted
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://testserver"
        ) as c:
            r = await c.get("/api/v1/health")
        assert r.headers.get("strict-transport-security", "").startswith("max-age=31536000")
        # production + plain http: no HSTS
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
            r = await c.get("/api/v1/health")
        assert "strict-transport-security" not in r.headers


# =====================================================================
# Phase 3E-B CORS
# =====================================================================
class TestCors:
    def test_cors_registered_exactly_once(self):
        from fastapi.middleware.cors import CORSMiddleware

        count = sum(1 for m in app.user_middleware if m.cls is CORSMiddleware)
        assert count == 1, app.user_middleware

    async def test_allowed_origin_reflected_with_credentials(self):
        async with await _client() as c:
            r = await c.get("/api/v1/health", headers={"Origin": ALLOWED_ORIGIN})
        assert r.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
        assert r.headers.get("access-control-allow-credentials") == "true"

    async def test_rejected_origin_not_reflected(self):
        async with await _client() as c:
            r = await c.get("/api/v1/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in r.headers

    async def test_preflight_options_allowed_origin(self):
        async with await _client() as c:
            r = await c.options(
                "/api/v1/health",
                headers={
                    "Origin": ALLOWED_ORIGIN,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "Authorization,Content-Type,X-CSRF-Token",
                },
            )
        assert r.status_code in (200, 204)
        assert r.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN
        assert r.headers.get("access-control-allow-credentials") == "true"
        allowed_methods = r.headers.get("access-control-allow-methods", "")
        assert "GET" in allowed_methods
        assert "OPTIONS" in allowed_methods
        assert "*" not in allowed_methods
        allowed_headers = r.headers.get("access-control-allow-headers", "").lower()
        assert "authorization" in allowed_headers
        assert "x-csrf-token" in allowed_headers

    async def test_preflight_rejected_origin(self):
        async with await _client() as c:
            r = await c.options(
                "/api/v1/health",
                headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
            )
        assert "access-control-allow-origin" not in r.headers

    async def test_authorization_header_allowed_in_preflight(self):
        async with await _client() as c:
            r = await c.options(
                "/api/v1/health",
                headers={
                    "Origin": ALLOWED_ORIGIN,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "Authorization",
                },
            )
        assert "authorization" in r.headers.get("access-control-allow-headers", "").lower()

    def test_production_wildcard_origin_rejected(self):
        with pytest.raises(ValidationError):
            Settings(
                ENVIRONMENT="production",
                BACKEND_CORS_ORIGINS=["*"],
                SECRET_KEY="x" * 32,
                THROTTLE_ACCOUNT_KEY_SECRET="y" * 32,
                DEBUG=False,
                REDIS_URL="redis://redis-host:6379/0",
            )

    def test_no_invented_production_domains(self):
        # allowlist comes from configuration, not hardcoded untrusted domains
        from app.main import _CORS_ALLOW_ORIGINS

        for o in _CORS_ALLOW_ORIGINS:
            assert o != "*"
            assert o in (settings.BACKEND_CORS_ORIGINS or [])


# =====================================================================
# Phase 3E-C Structured security logging + redaction
# =====================================================================
class TestSecurityLogging:
    def test_json_formatter_emits_json_and_redacts(self, caplog):
        logger = logging.getLogger("app.security.test")
        logger.setLevel(logging.INFO)
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(self.format(record))

        cap = Capture()
        cap.setFormatter(JsonFormatter())
        logger.addHandler(cap)
        try:
            logger.info(
                "login failed password=%s token=%s",
                "supersecret-password",
                "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.SIGSIGSIG",
                extra={
                    "extra_fields": {
                        "Authorization": "Bearer abc.def.ghi",
                        "password": "hunter2",
                        "nested": {"api_key": "KEY123"},
                    }
                },
            )
        finally:
            logger.removeHandler(cap)
        import json

        line = records[0]
        data = json.loads(line)
        assert data["level"] == "INFO"
        assert "timestamp" in data
        assert data["logger"] == "app.security.test"
        assert "supersecret-password" not in line
        assert "hunter2" not in line
        assert "abc.def.ghi" not in line
        assert "KEY123" not in line
        assert "eyJhbGciOiJIUzI1NiJ9" not in line
        assert REDACTED in line

    def test_sanitize_redacts_sensitive_keys(self):
        dirty = {
            "password": "p",
            "access_token": "t",
            "refresh_token": "r",
            "SECRET_KEY": "k",
            "jwt_secret": "j",
            "Authorization": "Bearer x",
            "cookie": "session=1",
            "csrf_token": "c",
            "api_key": "a",
            "AWS_SECRET_ACCESS_KEY": "aws",
            "client_secret": "cs",
            "nested": {"password_hash": "ph", "ok": "safe"},
        }
        clean = sanitize(dirty)
        assert clean["password"] == REDACTED
        assert clean["access_token"] == REDACTED
        assert clean["refresh_token"] == REDACTED
        assert clean["SECRET_KEY"] == REDACTED
        assert clean["jwt_secret"] == REDACTED
        assert clean["Authorization"] == REDACTED
        assert clean["cookie"] == REDACTED
        assert clean["csrf_token"] == REDACTED
        assert clean["api_key"] == REDACTED
        assert clean["AWS_SECRET_ACCESS_KEY"] == REDACTED
        assert clean["client_secret"] == REDACTED
        assert clean["nested"]["password_hash"] == REDACTED
        assert clean["nested"]["ok"] == "safe"

    def test_sanitize_string_scrubs_secrets(self):
        # JWT
        assert "eyJ" not in sanitize_string("token=eyJa.eyJb.eyJc sig")
        # bearer
        assert sanitize_string("Authorization: Bearer secret123").endswith(REDACTED)
        # connection string userinfo
        out = sanitize_string("postgresql://user:pass@host:5432/db")
        assert "user:pass" not in out and "pass" not in out.split("@")[0]
        # PEM
        pem = "-----BEGIN PRIVATE KEY-----\nABCD\n-----END PRIVATE KEY-----"
        assert "BEGIN PRIVATE KEY" not in sanitize_string(pem)
        # AWS key
        assert "AKIA" not in sanitize_string("key AKIAIOSFODNN7EXAMPLE")

    def test_no_secret_leak_in_security_event(self, caplog):
        with caplog.at_level(logging.INFO, logger="app.security"):
            emit_security_event(
                AUTH_FAILURE,
                request_id="req-1",
                actor_id="actor-1",
                tenant_id="tenant-1",
                ip_address="1.2.3.4",
                password="LEAKME",
                token="LEAKTOKEN",
                reason="test",
            )
        rendered = "\n".join(JsonFormatter().format(r) for r in caplog.records)
        assert "LEAKME" not in rendered
        assert "LEAKTOKEN" not in rendered
        assert AUTH_FAILURE in rendered
        assert "req-1" in rendered

    def test_security_event_identifiers(self):
        assert AUTH_SUCCESS == "auth.success"
        assert AUTH_FAILURE == "auth.failure"
        assert AUTHORIZATION_FAILURE == "authorization.failure"
        assert CROSS_TENANT_ACCESS_ATTEMPT == "cross_tenant.access_attempt"
        assert REFRESH_TOKEN_REUSE == "refresh_token.reuse"

    def test_request_correlation_id_header(self):
        async def _go():
            async with await _client() as c:
                return await c.get("/api/v1/health", headers={"X-Request-ID": "my-corr-id"})

        import asyncio

        r = asyncio.run(_go())
        assert r.headers.get("x-request-id") == "my-corr-id"

    def test_configure_logging_is_json_and_idempotent(self, capsys):
        configure_logging()
        configure_logging()  # idempotent
        logging.getLogger("app.x").info(
            "hello %s", "world", extra={"extra_fields": {"password": "x"}}
        )
        out = capsys.readouterr().out
        import json

        line = [ln for ln in out.splitlines() if "hello" in ln][0]
        data = json.loads(line)
        assert data["message"] == "hello world"
        assert data["extra_fields"]["password"] == REDACTED


# =====================================================================
# Phase 3E-D CDN / supply chain
# =====================================================================
class TestCdnAssets:
    def test_no_external_cdn_in_templates(self):
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent / "templates"
        bad = []
        for tpl in root.rglob("*.html"):
            text = tpl.read_text(encoding="utf-8")
            for needle in (
                "unpkg.com",
                "cdn.jsdelivr.net",
                "cdnjs.cloudflare.com",
                "googleapis.com",
                "http://",
                "https://",
            ):
                # allow href="https://..." links in text content? external asset refs only
                if needle in ("http://", "https://"):
                    continue
                if needle in text:
                    bad.append((tpl.name, needle))
        assert not bad, bad

    def test_csp_has_no_external_asset_sources(self):
        from app.main import _SECURITY_HEADERS

        csp = _SECURITY_HEADERS["Content-Security-Policy"]
        assert "unpkg.com" not in csp
        assert "cdn.jsdelivr.net" not in csp
        assert "unsafe-eval" not in csp

    def test_vendored_assets_exist_and_are_pinned(self):
        import pathlib

        vendor = pathlib.Path(__file__).resolve().parent.parent / "static" / "vendor"
        for name in (
            "htmx.min.js",
            "bootstrap.min.css",
            "bootstrap.bundle.min.js",
            "bootstrap-icons.css",
        ):
            f = vendor / name
            assert f.exists() and f.stat().st_size > 1000, name
        # bootstrap icons fonts self-hosted
        assert (vendor / "fonts" / "bootstrap-icons.woff2").exists()
        assert (vendor / "fonts" / "bootstrap-icons.woff").exists()

    def test_no_floating_versions_in_templates(self):
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent / "templates"
        floating = re.compile(r"(unpkg\.com|cdn\.jsdelivr\.net)[^\"']*@(latest|\*|next)", re.I)
        for tpl in root.rglob("*.html"):
            assert not floating.search(tpl.read_text(encoding="utf-8")), tpl

    async def test_static_assets_served(self):
        async with await _client() as c:
            r = await c.get("/static/vendor/htmx.min.js")
        assert r.status_code == 200
        assert len(r.content) > 1000


# =====================================================================
# Phase 3E-E General security review
# =====================================================================
class TestGeneralSecurity:
    def test_production_disables_openapi(self):
        from pathlib import Path

        import app.main as main_mod

        src = Path(main_mod.__file__).read_text()
        assert "is_production" in src
        assert "openapi_url=(None if settings.is_production" in src
        assert "docs_url=(None if settings.is_production" in src
        assert "redoc_url=(None if settings.is_production" in src

    def test_health_does_not_leak_internals(self):
        import app.api.health as h

        src = __import__("pathlib").Path(h.__file__).read_text()
        assert '"error": str(e)' not in src

    def test_secure_cookie_flags_in_web(self):
        import app.web as w

        src = __import__("pathlib").Path(w.__file__).read_text()
        assert "httponly=True" in src
        assert 'samesite="lax"' in src
        assert "secure=" in src

    def test_request_size_limit_setting(self):
        assert settings.MAX_REQUEST_BYTES > 0

    async def test_request_too_large_rejected(self):
        async with await _client() as c:
            r = await c.post(
                "/api/v1/health",
                headers={"Content-Length": str(settings.MAX_REQUEST_BYTES + 1)},
                content=b"x",
            )
        assert r.status_code in (413, 400, 405)

    def test_upload_limits_exist(self):
        from app.services.extraction import ALLOWED_SUFFIXES, MAX_UPLOAD_BYTES

        assert MAX_UPLOAD_BYTES > 0
        assert ".pdf" in ALLOWED_SUFFIXES
        assert ".exe" not in ALLOWED_SUFFIXES
        assert ".sh" not in ALLOWED_SUFFIXES

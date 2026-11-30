"""Phase 3F-E: per-request CSP nonce (non-browser invariants).

Browser verification: docs/CSP_NONCE_BROWSER_TEST.md.
"""

from __future__ import annotations

import re

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.main import app


async def _client(**headers):
    return AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver", headers=headers
    )


def _nonce(header: str) -> str | None:
    m = re.search(r"script-src 'self' 'nonce-([^']+)'", header)
    return m.group(1) if m else None


@pytest.mark.asyncio
async def test_csp_nonce_present_and_changes_between_responses(monkeypatch):
    monkeypatch.setattr(settings, "CSP_NONCE_ENABLED", True)
    monkeypatch.setattr(settings, "CSP_REPORT_ONLY", False)
    async with await _client() as c:
        r1 = await c.get("/login")
        r2 = await c.get("/login")
    h1, h2 = r1.headers["content-security-policy"], r2.headers["content-security-policy"]
    n1, n2 = _nonce(h1), _nonce(h2)
    assert n1 and n2 and n1 != n2
    assert "unsafe-inline" not in h1
    assert "unsafe-eval" not in h1
    assert r1.headers.get("cache-control") == "no-store"


@pytest.mark.asyncio
async def test_nonce_applied_to_inline_scripts_in_rendered_html(monkeypatch):
    monkeypatch.setattr(settings, "CSP_NONCE_ENABLED", True)
    async with await _client() as c:
        r = await c.get("/login")
    nonce = _nonce(r.headers["content-security-policy"])
    assert nonce
    assert f'<script nonce="{nonce}">' in r.text
    assert f'<style nonce="{nonce}">' in r.text
    assert "unsafe-inline" not in r.text
    assert "onclick=" not in r.text.lower()


@pytest.mark.asyncio
async def test_report_only_mode(monkeypatch):
    monkeypatch.setattr(settings, "CSP_NONCE_ENABLED", True)
    monkeypatch.setattr(settings, "CSP_REPORT_ONLY", True)
    async with await _client() as c:
        r = await c.get("/login")
    assert "content-security-policy-report-only" in r.headers
    assert "content-security-policy" not in {k.lower() for k in r.headers}
    monkeypatch.setattr(settings, "CSP_REPORT_ONLY", False)


@pytest.mark.asyncio
async def test_disabled_nonce_mode_keeps_strict_policy(monkeypatch):
    monkeypatch.setattr(settings, "CSP_NONCE_ENABLED", False)
    async with await _client() as c:
        r = await c.get("/login")
    h = r.headers["content-security-policy"]
    assert "unsafe-inline" not in h
    assert "unsafe-eval" not in h


def test_no_hx_on_or_eval_workarounds():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "templates"
    for tpl in root.rglob("*.html"):
        text = tpl.read_text(encoding="utf-8")
        assert "hx-on=" not in text
        assert "unsafe-eval" not in text


def test_modal_templates_carry_nonce():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "templates" / "modals"
    for name in ("new-customer.html", "new-document.html"):
        text = (root / name).read_text(encoding="utf-8")
        assert '<script nonce="{{ csp_nonce }}">' in text, name

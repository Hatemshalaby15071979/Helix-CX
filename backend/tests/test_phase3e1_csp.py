"""Phase 3E.1 CSP / HTMX non-browser regression tests.

Real Chromium validation is documented in docs/CSP_HTMX_BROWSER_TEST.md.
These tests assert the invariants that keep that result true without requiring
a browser in the backend test environment.
"""

from __future__ import annotations

from pathlib import Path

from app.main import _SECURITY_HEADERS

BACKEND = Path(__file__).resolve().parent.parent
TEMPLATES = BACKEND / "templates"


def test_csp_no_unsafe_eval_no_wildcard_no_external():
    csp = _SECURITY_HEADERS["Content-Security-Policy"]
    assert "unsafe-eval" not in csp
    assert "unpkg.com" not in csp and "cdn.jsdelivr.net" not in csp
    assert "default-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp


def test_permissions_policy_no_unrecognized_features():
    pp = _SECURITY_HEADERS["Permissions-Policy"]
    assert "ambient-light-sensor" not in pp
    assert "battery=" not in pp
    assert "unsafe-eval" not in pp


def test_htmx_alloweval_disabled_in_base_template():
    html = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert "htmx.config.allowEval = false" in html
    assert "unsafe-eval" not in html


def test_no_hx_on_eval_expressions_in_templates():
    for tpl in TEMPLATES.rglob("*.html"):
        text = tpl.read_text(encoding="utf-8")
        assert "hx-on=" not in text, tpl
        assert "hx-vals" not in text, tpl
        assert "hx-vars" not in text, tpl


def test_htmx_selfhosted_pinned_and_csrf_preserved():
    html = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert 'src="/static/vendor/htmx.min.js"' in html
    assert "https://unpkg.com" not in html
    assert 'hx-headers=\'{"X-CSRF-Token": "{{ csrf_token }}"}\'' in html
    vendor = BACKEND / "static" / "vendor" / "htmx.min.js"
    assert vendor.exists()
    assert 'version:"1.9.6"' in vendor.read_text(encoding="utf-8", errors="ignore")

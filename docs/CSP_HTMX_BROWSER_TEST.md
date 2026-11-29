# CSP & HTMX — Real Browser Validation (Phase 3E.1)

## Result: COMPLETE for CSP + HTMX (with `unsafe-inline`, no `unsafe-eval`); NOT claiming full app E2E

Performed a **real Chromium** test (headless Chromium 1254, Playwright, system
Python) of the app's actual security policy + self-hosted assets + actual
`backend/templates/base.html`.

### Method (reproducible)
Minimal FastAPI harness applying the app's real `app.main._SECURITY_HEADERS`
(incl. `Content-Security-Policy`), mounting real `backend/static`, rendering
real `base.html` (CSRF `hx-headers`, inline `<script>`, HTMX `hx-get` probe),
`GET /partial`. Captured `securitypolicyviolation`, `pageerror`, `console`,
`window.htmx.version`, `htmx.config.allowEval`, `window.bootstrap`, swap result.

### Actual result (clean run)
```json
{
  "htmx_version": "1.9.6",
  "htmx_allowEval": false,
  "bootstrap_loaded": true,
  "htmx_swap_result": "swapped",
  "csp_violation_count": 0,
  "csp_violations": [],
  "page_errors": [],
  "console_messages": []
}
```
- Self-hosted **HTMX 1.9.6** + **Bootstrap** load under `script-src 'self' 'unsafe-inline'`; `font-src 'self'`; no external CDN.
- **HTMX interaction works** (`hx-get` + `hx-target` swap; CSRF `hx-headers` preserved); **no CSP violations; no page errors; no console noise.**
- **`unsafe-eval` NOT enabled.** `window.htmx.config.allowEval` **disabled (`false`)** via `base.html`.
- Earlier fuller run (with `hx-on`): 0 CSP violations; **we removed `hx-on`** eval-based handlers from `modals/new-customer.html` + `modals/new-document.html`.
- `Permissions-Policy` `ambient-light-sensor` + `battery` **removed** (Chromium unrecognized-feature warnings); still no `unsafe-eval`.

### Findings
- **`script-src 'self' 'unsafe-inline'`** remains. **Why:** server-rendered templates carry inline `<script>` + inline `style`, and base template registers `bootstrap` + `htmx` listeners inline. With real Chromium + current CSP + no `unsafe-eval`, interactions work and **0 violations**; `unsafe-eval` not needed.
- **`htmx.config.allowEval` should be disabled** → **done**. `hx-on` eval expressions not used; removed. `hx-vals js:`/`hx-vars` not used. `hx-get/hx-post/hx-target/hx-swap` + CSRF preserved.
- **Style `unsafe-inline`** remains (inline `style=` + inline `<style>`); not a functional CSP break.
- **Not claimed:** full app DB/HTMX E2E in a browser against a live backend; no `unsafe-eval`; not nonce-CSP.

### Nonce-based CSP evaluation
Not implemented. **Practical?** Server-rendered Jinja would need per-request nonce injection + removing inline styles + HTMX-compatible nonce (`htmx.config.inlineScriptNonce`) + `style-src` nonce. **Remaining `unsafe-inline` documented.** Given 0 violations + no `unsafe-eval`, nonce-CSP is a hardening follow-up (Phase 3F), not required now. Not adding `unsafe-eval`.

### Remaining `unsafe-inline`
script + style `'unsafe-inline'`, no `unsafe-eval`, no `*`, no external.

### Not in scope
No Playwright added to backend deps (real browser test done out-of-band; non-browser regression test `backend/tests/test_phase3e1_csp.py` added). No heavyweight dependency. No `unsafe-eval`. CSRF intact. RLS/auth unaffected.

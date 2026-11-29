# CSP Nonce — Real Browser Verification (Phase 3F-E)

**Result: COMPLETE for nonce-based CSP with `unsafe-inline` removed; modal full-interaction browser test = PARTIAL (templates verified).** Not claiming production.

## Implementation

- Per-response `secrets.token_urlsafe(24)` nonce in `security_headers` middleware; stored on `request.state.csp_nonce`; `app.web._render` injects `csp_nonce` into every Jinja render.
- `script-src 'self' 'nonce-<nonce>'`, `style-src 'self' 'nonce-<nonce>'`; **`unsafe-inline` removed** from both; **`unsafe-eval` never added**; `Cache-Control: no-store` on nonced responses; optional `CSP_REPORT_ONLY`.
- Nonce applied to all inline `<script>` + `<style>` blocks in `base.html` and `modals/new-customer.html`, `modals/new-document.html`. Inline `style=` attributes eliminated. HTMX `includeIndicatorStyles=false` (its injected `<style>` lacked a nonce) with equivalent nonced CSS. `htmx.config.allowEval=false`.

## Real Chromium result (Chromium 1254 + Playwright; local harness serving actual `base.html` + app `_SECURITY_HEADERS` + self-hosted assets)

```json
{
  "nonce_changes": true,
  "nonce_in_header_and_html": true,
  "csp_has_unsafe_inline": false,
  "csp_has_unsafe_eval": false,
  "htmx": {"version": "1.9.6", "allowEval": false},
  "htmx_swap_result": "swapped",
  "csrf_hx_headers_preserved": true,
  "unauthorized_inline_script_executed": false,
  "csp_violation_count": 0,
  "csp_violations": [],
  "page_errors": []
}
```

Before enabling `htmx.config.includeIndicatorStyles=false`, Chromium reported `style-src-elem|inline` violation from HTMX's auto-injected indicator `<style>`; fixed with nonced CSS. The single console error in the final run is the **deliberate** unauthorized-script injection: it was **blocked** (`unauthorized_inline_script_executed=false`), confirming nonce enforcement.

Modal templates are verified to carry the nonce in unit tests; a full modal-open interaction in a real browser was not exercised (PARTIAL). CSRF `hx-headers` preserved; HTMX swap works. **No `unsafe-eval`/`unsafe-inline`, no `*`; no external CDN.**

**Not claimed:** production browser deployment or full live app E2E against DB/Redis/Ollama.

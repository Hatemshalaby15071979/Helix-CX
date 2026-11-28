# CDN & Frontend Supply Chain

Phase 3E-D removed external CDN dependencies; frontend assets are **self-hosted
and version-pinned**. No `@latest`/`@*`/`@next`. No SRI needed since no remote
asset. Application rendering + static serving tested.

## Previously external (now removed)

| Was (CDN URL, pinned) | Version | Now self-hosted |
|---|---|---|
| `https://unpkg.com/htmx.org@1.9.6` | **HTMX 1.9.6** | `backend/static/vendor/htmx.min.js` |
| `https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css` | **Bootstrap 5.3.2** | `backend/static/vendor/bootstrap.min.css` |
| `https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js` | **Bootstrap 5.3.2** | `backend/static/vendor/bootstrap.bundle.min.js` |
| `https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.0/font/bootstrap-icons.css` | requested `@1.11.0` | `backend/static/vendor/bootstrap-icons.css` + `fonts/bootstrap-icons.woff(2)` |

`cdn.jsdelivr.net` + `unpkg.com` removed from template + CSP. Served `/static`
(`StaticFiles`, `backend/static`). Original license banners retained in files.

## Version accuracy note

Files were downloaded from the **previously-pinned exact versions**; **not
replaced with an unverified version.** However, in-file headers report: Bootstrap
**v5.3.2** ✓; HTMX **version:"1.9.6"** ✓; Bootstrap Icons header says **v1.10.5**
(for requested `@1.11.0`, jsdelivr served bytes whose header reads v1.10.5;
`@1.11.1` reads v1.11.1). The exact self-hosted bytes are what is served; no
floating version; functionality verified. This header nuance is documented
rather than silently normalised. No unverified replacement.

## Licenses

HTMX MIT; Bootstrap MIT; Bootstrap Icons MIT/OFL; original headers preserved.

## Remaining third-party asset dependencies & security assumptions

- **None external.** Browser-native rendering only.
- CSP `script-src 'self' 'unsafe-inline'` + `style-src 'self' 'unsafe-inline'`
  (server-rendered inline + HTMX); **not nonce-CSP**; `unsafe-eval` not enabled;
  HTMX `allowEval` interaction in-browser not re-tested; documented.
- Inline `<script>` in templates. `data:` images allowed. No `@font-face`
  external.
- Recommend SRI if a CDN is re-introduced; not needed now.

# Phase 6 — Frontend Architecture (Helix-CX Enterprise Console)

## 0. Existing stack (preserved)
The repository already ships a server-rendered UI: **Jinja2 templates + HTMX +
Bootstrap 5** in `backend/templates` and `backend/static`, authenticated by a
signed session cookie (`helix_session`) with double-submit CSRF. This phase extends
that stack; it does not introduce React/Vue or a second auth system.

## 1. Application architecture
- **Pages**: `/` overview, `/workspace` agent workspace, `/approvals` approval center,
  `/supervisor` supervisor dashboard, `/voice` voice workspace, `/admin` admin console.
- **Fragments**: HTMX partials under `/workspace/*`, `/approvals/*`, etc. swapped into
  named targets. All state-changing fragment requests carry the CSRF header from `base.html`.
- **Auth**: `current_principal(request, session)` from `app/web.py` — tenant/actor only
  from the signed cookie Principal. Every page re-verifies conversation/approval ownership.
- **API integration**: the UI calls backend *services and routers* directly through
  server-side handlers in `app/web_enterprise.py` (no duplicated business logic, no
  frontend-only state as authorization). JSON endpoints are reused where appropriate.

## 2. Design system
`static/css/helix.css` defines tokens (colour, spacing, radius, typography), an
enterprise density scale, cards/tables/forms/badges, and `[dir="rtl"]` overrides.
Bootstrap remains the structural base; Helix CSS is the consistent layer on top.

## 3. Real-time updates
HTMX polling with event/execution identifiers for approval, agent and voice state.
Every event carries a stable id; the client de-duplicates and ignores stale ordering.
On connection loss, state is re-read from authenticated REST/HTML endpoints.

## 4. Voice authentication (browser-compatible)
Browser WebSocket cannot set an `Authorization` header. The existing voice WS requires
a bearer header. This phase adds a **short-lived, single-use voice connection ticket**:
- issued by authenticated HTTPS (`POST /api/v1/voice/connection-ticket`) bound to the
  Principal, tenant, session and conversation;
- expires in seconds (`VOICE_TICKET_TTL_SECONDS`, default 30);
- single-use (marked consumed atomically);
- passed as the only WS query parameter (`?ticket=...`) and exchanged server-side;
- no long-lived JWT in URLs; replay rejected; original header auth still accepted.

## 5. Localization and RTL
`app/i18n.py` provides ar/en dictionaries and `dir_for(lang)`. The language is a
preference cookie (never an identity source). `base.html` sets `<html lang dir>`.
`[dir="rtl"]` rules mirror navigation, tables, sidebars and Alerts; mixed-direction
values (emails, IDs, phone numbers) use `dir="ltr"` + `unicode-bidi: isolate`.

## 6. Accessibility & responsive
Semantic landmarks, ARIA labels, focus-visible styles, keyboard-operable controls,
`prefers-reduced-motion`, WCAG AA contrast, and Bootstrap breakpoints for desktop,
tablet and mobile. RTL is verified at each breakpoint.

## 7. Security
Cookie auth + CSRF; Jinja autoescape; no `innerHTML` with untrusted content (textContent
only); safe Markdown via server rendering; no secrets in browser storage; backend
authorization for every consequential action; CSP-compatible inline JS (nonced).

## 8. Testing
Unit tests for i18n/RTL and API clients; integration tests for authenticated pages,
fragments, approval actions and voice ticket lifecycle; accessibility/static checks;
backend regression suites must remain green.

## 9. Provider status
Real STT/TTS providers remain externally blocked. The Voice Workspace visibly reports
`provider unavailable / configuration required`; simulated development fixtures are
labelled and never presented as live voice.

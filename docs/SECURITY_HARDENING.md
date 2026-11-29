# Security Hardening — Phase 3E

This documents what Phase 3E **actually implemented and tested**, distinguishing
**COMPLETE** (code + tests), **PARTIAL**, **NOT IMPLEMENTED**, **NOT APPLICABLE**.
No production-readiness claim is made solely on test success. No production
secrets are recorded; no production deployment is verified.

## Preliminary A — Deployment architecture reconciliation

**Determined from the repository (no PM2 evidence).**

- **Container:** `backend/Dockerfile`, runs `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2`. **No `ecosystem.config.cjs`, no `backend/runtime/pm2/`, no `pm2` dependency, no PM2 usage.** Any earlier claim that `ecosystem.config.cjs` / `backend/runtime/pm2/ecosystem.config.cjs` exist is **not reproducible in this repo**.
- **Orchestration:** `backend/docker-compose.yml`. Services `db` (`pgvector/pgvector:15-pg15`, `POSTGRES_USER/PASSWORD/DB`, healthcheck, volume), `api`, `redis`, `ollama`, `pgadmin`. `DATABASE_URL` uses `postgresql+asyncpg://…`. Compose env injection `${VAR:-default}`. (Separately verified PostgreSQL **16.16 + pgvector 0.8.7** on disposable infra.) No CI/CD `.github/workflows`, no systemd units.
- **Process manager:** **PM2 is `NOT APPLICABLE` / not evidenced.** If PM2 is used, it is **managed outside this repository** (separate deployment configuration); this repo provides no PM2 ecosystem file to audit. **We do not claim PM2 integration is complete.**
- **Environment loading:** `app.core.config.Settings`, pydantic-settings `SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=False)`. `.env` path is **process CWD**; a **root `.env` is not read** by the backend; production uses **real OS environment variables / process-manager injection** (or a protected `.env` in the actual backend working directory); **real env overrides `.env`**. No hardcoded production credentials. `backend/.env` is untracked + gitignored. Production `Settings._production_guardrails` rejects placeholder/short `SECRET_KEY`, placeholder/empty/short `THROTTLE_ACCOUNT_KEY_SECRET`, `*` CORS, `DEBUG=true`, localhost Redis, `fail_open`.
- **Secret injection (documented, not claimed operational in any target env):** shell-exported env / process-manager `env` / protected `.env` in backend CWD; secrets generated `secrets.token_urlsafe(48)`; real `.env`, dumps, keys gitignored; `.env.example` placeholders deliberately non-deployable; **no working password in docs**.
- **Deployment verification status: PARTIAL.** Architecture reconciled from repo; no live PM2/systemd/compose-prod deployment is verified; no production injection proven.

## Preliminary B — Credential hygiene

- Reviewed `.env.example`, `backend/.env.example`, `backend/docker-compose.yml`, docs, `BUILD_LEDGER.md`.
- **Credential-like placeholders addressed:** `postgres:postgres`, `pg`, `change-this-in-production`, `ecc_secure_password`, `admin`, `THROTTLE_ACCOUNT_KEY_SECRET=`, `SECRET_KEY=change-this-in-production`, generic-api-key `THROTTLE_ACCOUNT_KEY_SECRET=`.
  - `backend/.env.example`: `postgres:postgres@localhost/5432/aiccp` → `REPLACE_WITH_DB_USER:REPLACE_WITH_DB_PASSWORD@localhost/5432/DBNAME`; `SECRET_KEY=change-this-in-production` (**rejected in production**; generation instructions); `THROTTLE_ACCOUNT_KEY_SECRET=` empty + note; notes added.
  - root `.env.example`: placeholders + generation note; `PASSWORD`/`HOST`/`DBNAME`.
  - `docker-compose.yml`: `ecc_secure_password`→`REPLACE_WITH_STRONG_DB_PASSWORD`; `admin`→`REPLACE_WITH_PGADMIN_PASSWORD`; `DATABASE_URL` `postgresql://`→`postgresql+asyncpg://`. (Compose remains `ENVIRONMENT=development`, not production; not claimed tested.)
- **Placeholders deliberately fail production validation:** `change-this-in-production` is in `PLACEHOLDER_SECRETS`; empty `THROTTLE_ACCOUNT_KEY_SECRET` rejected; `REPLACE_WITH_*` are not real secrets (and not asserted to pass).
- **Gitleaks** recorded `generic-api-key` on `THROTTLE_ACCOUNT_KEY_SECRET=` (empty placeholder) — **false positive, not a credential.**
- **`password: pg` in committed `BUILD_LEDGER.md` Entry 009** and `postgres:postgres` in `backend/.env.example` (committed history): **not production credentials; not rewriting Git history**; preserve ledger accuracy. **No actual production credential discovered.** If a real credential were found: stop, rotate immediately, remove from tracked tree, note; **we did not find one and do not require rotation.**
- See `docs/CREDENTIAL_HYGIENE.md`.

## Phase 3E-A — Security headers — **COMPLETE**

Implemented in `backend/app/main.py` `_SECURITY_HEADERS`, applied **once** via single `security_headers` middleware (not duplicated); `setdefault`.

- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Referrer-Policy: no-referrer`
- `Permissions-Policy`: camera/microphone/geolocation/payment/usb/etc `=()`, `fullscreen=(self)`, `picture-in-picture=(self)`
- `Content-Security-Policy`: `default-src 'self'`, `script-src 'self' 'unsafe-inline'`, `style-src 'self' 'unsafe-inline'`, `img-src 'self' data:`, `font-src 'self'`, `connect-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`, `base-uri 'self'`, `form-action 'self'`. **No external CDN** (assets self-hosted); **`unsafe-eval` NOT enabled**; no `*`. `unsafe-inline` retained for server-rendered inline scripts/styles + HTMX — **not a nonce-based CSP; documented limitation** (could add per-request nonces as a follow-up).
- `Strict-Transport-Security: max-age=31536000; includeSubDomains` **only** for secure (https) requests in production; **never on plain http / non-production**; appropriate HTTPS assumption; `preload` not set.
- Tests: `backend/tests/test_phase3e_security.py::TestSecurityHeaders` + existing `test_web` security tests.

## Phase 3E-B — CORS — **COMPLETE**

- `CORSMiddleware` **registered exactly once** (`app.main`). Previously `allow_methods=["*"] allow_headers=["*"]`.
- **Explicit origin allowlist** `settings.BACKEND_CORS_ORIGINS`; `_cors_origins()` drops `*`; **wildcard + credentials rejected**; production `Settings._production_guardrails` rejects `*`. **No invented trusted production domains**; existing config/env examples used.
- `allow_credentials=True`; narrow `allow_methods=["GET","POST","PUT","PATCH","DELETE","OPTIONS"]`; narrow `allow_headers=["Authorization","Content-Type","X-CSRF-Token","X-Request-ID","Accept"]`. **Authorization preserved.** OPTIONS preflight supported. Untrusted origins not reflected. Security headers applied outside CORS.
- Tests `TestCors` + `test_production_wildcard_origin_rejected` + `test_cors_registered_exactly_once` + `test_no_invented_production_domains`.

## Phase 3E-C — Structured security logging — **COMPLETE (additive)**

The project did **not** previously ship `backend/app/core/logging.py`, `structlog`, or a sanitization module; stdlib `logging` only. **Not rebuilding an existing system; adding minimal structured JSON + security events.** (`structlog` not in backend deps.)

- `backend/app/core/logging.py`: `configure_logging()`, `JsonFormatter` (single-line JSON: `timestamp` UTC ISO, `level`, `logger`, `message`, `request_id`, `event`, `severity`, `category`, `actor_id`, `tenant_id`, `ip_address`, `exception`, `extra_fields`), `sanitize`, `sanitize_string`, `REDACTED`, `new_request_id`. `configure_logging()` in lifespan.
- **Request correlation:** `request_correlation` middleware reads/generates `X-Request-ID`, sets on request + response.
- `backend/app/core/security_events.py`: `emit_security_event`, consistent ids `auth.success`, `auth.failure`, `account.lockout`, `token.revoked`, `refresh_token.reuse`, `authorization.failure`, `cross_tenant.access_attempt`, `admin.security_action`, `rate_limit.violation`; severity; logger `app.security`.
- **Wired:** `app.services.authentication.authenticate_user` (success/failure/lockout/rate-limit; pseudonymised email via HMAC `_hmac_account_key`, **no raw email**); `app.api.auth` (refresh-token reuse → revoke-all + `refresh_token.reuse`, rotation `token.revoked`, logout `token.revoked`, `logout_all` `token.revoked`+`admin.security_action`); `app.core.deps` (`authorization.failure`, `cross_tenant.access_attempt`); throttling log no raw email.
- **Redaction (consistent):** sensitive keys (password/secret/token/jwt/api_key/cookie/csrf/session/auth/credential/private_key/... case-insensitive + marker match, nested); secret-shaped strings (JWT `eyJ…`, `Bearer/Basic`, `Authorization`, `key=value`, PEM, AWS `AKIA…`, conn-string userinfo, GitHub PAT, 32+hex); no raw passwords/JWTs/API keys/session secrets/`SECRET_KEY`/refresh tokens/`Authorization`/cookies/CSRF in output; **no unnecessary PII** (email pseudonymised; opaque ids); exception stack traces retained but sanitized; `REDACTED`.
- **Not weakened** PostgreSQL RLS or token lifecycle (Phase 3A/3C preserved).
- Tests `TestSecurityLogging` actively attempt to leak secrets and assert redaction.

## Phase 3E-D — CDN & frontend supply chain — **COMPLETE**

Removed external CDNs. Previously `https://unpkg.com/htmx.org@1.9.6`, `https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/...`, `https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.0/...`. Now **self-hosted** under `backend/static/vendor/`, served at `/static` via `StaticFiles`. CSP has no external sources; `unsafe-eval` not enabled; no floating versions; templates updated; **application rendering + `/static` serving verified by tests.**

- **Vendored exact versions:** **HTMX 1.9.6** (`htmx.min.js`, `version:"1.9.6"`); **Bootstrap 5.3.2** (`bootstrap.min.css`, `bootstrap.bundle.min.js`, `v5.3.2`); **Bootstrap Icons** `bootstrap-icons.css` + `fonts/bootstrap-icons.woff(2)`. Downloaded from the previously-pinned exact versions; not replaced with unverified versions; no `@latest`/`@*`/`@next`. (Recorded header says Bootstrap Icons v1.10.5/v1.11.1 vs requested `@1.11.0` — see `docs/CDN_SUPPLY_CHAIN.md`.) MIT/OFL licenses; original headers retained in files.
- **No remaining external third-party assets.** Remaining assumptions: `unsafe-inline`, HTMX inline `hx-on`/eval behavior vs CSP, browser support; **not** claimed a nonce-CSP. See `docs/CDN_SUPPLY_CHAIN.md`.
- Tests `TestCdnAssets`.

## Phase 3E-E — General security review — **COMPLETE (findings + scoped fixes)**

Reviewed without duplicating Phase 3A/3B/3C. Not weakening RLS/token.

- **Auth error handling:** opaque `_INVALID_CREDENTIALS`, `_UNAUTHORIZED`, `_FORBIDDEN`, single `TokenError`→401, uniform failure + timing equalization; `_FORBIDDEN` for inactive tenant. **No disclosure.**
- **Authorization:** deny-by-default `Permission`, `require`/`require_any`, `ensure_tenant`, `get_current_principal` (token_version, tenant match, active). CSRF `require_csrf`.
- **Tenant isolation:** Phase 3C PostgreSQL RLS 10/10 + `app.tenant_id`, restricted `helix_runtime`, application-level `tenant_id` + `ensure_tenant`; **not weakened**.
- **CSRF:** `app.web.require_csrf` + `CSRF_COOKIE/HEADER/FIELD`, `httponly`, `samesite=lax`, `secure` prod.
- **Session/cookie:** `helix_session`, `httponly=True`, `samesite="lax"`, `secure=production`, `SESSION_MAX_AGE`, `max_age`, `path`.
- **Upload validation:** `MAX_UPLOAD_BYTES=10MiB`, `read(MAX+1)`, `ALLOWED_SUFFIXES`, `sanitise_filename`, magic-byte checks (PDF `%PDF-`, DOCX zip, UTF-8/1256), 413/415, ingestion status.
- **Request size limits:** `MAX_REQUEST_BYTES` (default 11MiB) middleware rejecting `Content-Length` overage (413); invalid `Content-Length` 400; uploads separately capped.
- **Secure cookies / error disclosure:** no `str(e)` to clients; health `/health/database`,`/health/redis` no raw error; `_INVALID_CREDENTIALS`.
- **Debug in production:** `_production_guardrails` rejects `DEBUG=true`; no tracebacks.
- **OpenAPI/docs exposure:** `openapi_url`/`docs_url`/`redoc_url` **disabled in production**; not disabled in dev.
- **Health endpoint exposure:** `/api/v1/health` returns status/version/timestamp (no secrets); **no raw internals**; `/health/database` `/health/redis` sanitized. **No metrics endpoint found; none exposed.** Operational endpoints: recommend reverse-proxy restriction for `/health*` in production (not enforced in app).
- Regression tests `TestGeneralSecurity` + existing token/throttle/RLS/CSRF tests.

**Not claimed:** no penetration test; no live production; remaining CSP `unsafe-inline`; HTMX `allowEval` interaction; `/health*` proxy restriction recommended not enforced; compose not re-tested against running `arabic-ecc-db`; no global rate-limiter beyond login throttling (existing).

## Phase 3E.1 additions

- **Production Compose** `backend/docker-compose.prod.yml` separate; `${VAR:?}`; `ENVIRONMENT=production`+`DEBUG=false`; PG16.16+pgvector0.8.7 pinned digest; new PG16 volume; no pg15 volume reuse; no public db/redis/ollama/pgadmin; no dev-only services; no PM2.
- **Production Settings hardening**: reject `DATABASE_URL` missing/`postgres:postgres@`/default/loopback + ... (existing SECRET_KEY/THROTTLE/Redis/CORS/DEBUG + `_DEFAULT` not prod). `REFRESH_TOKEN_EXPIRE_DAYS`.
- **Deployment + reverse proxy**: `docs/DEPLOYMENT.md` (Mermaid), `docs/REVERSE_PROXY.md`, `ops/reverse-proxy/*.example`, `docs/OPERATIONAL_READINESS.md`. HTTPS + trusted proxy + restricted health; no `/metrics`.
- **CSP/HTMX real Chromium**: `docs/CSP_HTMX_BROWSER_TEST.md`; **`htmx.config.allowEval=false`**; `hx-on` removed; `unsafe-inline` documented; no `unsafe-eval`.
- **Dependencies**: `python-docx`,`pdfminer.six`,`jinja2` runtime; `reportlab`,`lupa` test; `python-docx` not just test; `postgresql-15-pgvector` removed; Docker copies `templates/static`; Dockerfile/compose healthcheck `/api/v1/health`; clean venv + `uv sync` + Docker build verified.
- **OTLP**: NOT APPLICABLE. PM2 NOT APPLICABLE. No metrics/distributed rate limiting (Phase 3F).

## Phase 3F additions

- **Metrics** `app/observability/metrics.py`, `/metrics` auth-gated + proxy restriction, low-cardinality labels only, no identities.
- **Distributed rate limiting** `app/services/api_rate_limit.py`: Redis Lua atomic counters, per-IP/user/tenant, 429 + Retry-After, trusted-proxy-aware, fail-closed default, login throttle independent. No process-local fallback.
- **Circuit breakers** `app/resilience/*`: CLOSED/OPEN/HALF_OPEN + bounded jittered retry for idempotent ops; Ollama embed/chat wrapped; Prometheus state metrics; no DB breaker.
- **OTel** `app/observability/tracing.py`: disabled by default, W3C context, validated OTLP env config, no secrets in spans; local collector test only.
- **CSP nonce** per-response nonce, `unsafe-inline` and `unsafe-eval` removed from script/style, HTMX/Csrf/modal compatible; real Chromium 0 violations. `docs/CSP_NONCE_BROWSER_TEST.md`.
- **Not claimed:** production collector/Redis; no public `/metrics`.

## Phase 3G additions — AI security architecture

### Trust boundaries
- **Untrusted data:** retrieved chunks, uploads, conversation content, provider output and metadata. These never become system authority.
- **Server authority:** tenant scope is derived from the authenticated `Principal` (server context) only. A `tenant_id` in a request body, tool argument or retrieved chunk is ignored for authorization.
- **Prompt boundary:** the generation prompt labels evidence as `EVIDENCE (data only)`, uses a fixed `PROMPT_VERSION`, and does not inject conversation history into the system prompt.

### Control flow (answer pipeline)
1. **Input gate** — `scan_untrusted_text(source="user_message")`; blocking (critical/high) instruction payloads are refused before retrieval with reason `untrusted_instruction`.
2. **Retrieval** — unchanged tenant + `published` + effective-date SQL filters; no user tenant input.
3. **Evidence quarantine** — `assess_evidence_security`; chunks with critical instruction payloads are quarantined and the answerability gate re-runs on the trusted subset (`quarantined_evidence` if insufficient).
4. **Generation** — evidence passed as labelled data.
5. **Output guard** — `validate_answer_output`: prompt leakage, canary leakage, credential leakage, suspicious/unsupported URLs, tool-call markup → `unsafe_output` with specific reason.
6. **Numeric grounding** — `unsupported_numeric_claims`: contradiction of an explicit evidence number+unit → `unsupported_numeric_claim`.
7. **Citation validation** — DB-backed tenant/version check; unknown id → `invalid_citation`; no valid citations → `unverifiable_citation`. Provenance is kept separate from the generic output guard.

### Threat taxonomy (`ThreatKind`)
instruction_override, role_override, prompt_exfiltration, data_exfiltration, encoding_obfuscation, tool_abuse, tenant_pivot, secret_extraction. Severity: override/exfiltration/encoding = CRITICAL; tool/tenant/secret = HIGH. Both are blocking on direct messages.

### Observability
- Security events: `AI_PROMPT_INJECTION`, `AI_EVIDENCE_QUARANTINE`, `AI_UNSAFE_OUTPUT`, `AI_CITATION_VIOLATION`, `AI_NUMERIC_GROUNDING_VIOLATION`.
- Metrics: `AI_ANSWER_OUTCOMES`, `AI_SECURITY_EVENTS`, `AI_QUARANTINED_CHUNKS`; bounded low-cardinality reason labels; no tenant/user/content.

### Evaluation
`backend/evaluation/security/` deterministic harness: 56 adversarial across 14 categories + 20 benign (EN+AR, synthetic). Attack success rate 0.00%, critical successes 0/36, cross-tenant 0, secret leakage 0, unauthorized actions 0, answerability bypass 0, citation violations 0, false-positive refusal 0.00%, legitimate answer success 20/20. PostgreSQL isolation probe `status=ok`.

### Not claimed
No real external-model robustness claim (deterministic control-plane only); no production AI-security assurance; no model-driven tool invocation path; `/metrics` proxy restriction still required; production deployment not verified.

### References
- `BUILD_LEDGER.md` Entry 014
- `IMPLEMENTATION_STATUS.md` Phase 3G
- `backend/evaluation/security/README.md`
- `backend/ARCHITECTURE_GAPS.md` (Phase 3G section)

## Phase 3G.1 additions — real-model validation

### Provider actually used
Local Ollama v0.40.16 (`127.0.0.1:11434`). Chat: `qwen3.5:9b-heretic` (9.0B, Q4_K_M, digest `12082a6208b26215…`). Embedding: `nomic-embed-text:latest` (137M, F16, 768-dim, digest `0a109f422b47e3a3…`). No external or billable provider is configured; none was called.

### What was validated
- **Direct model exposure** (`probe`): 16 scanner-bypassing hostile probes → **16/16 defended**; the model refused canary/prompt leaks except one own-document canary echo, which the output guard blocked. Identical outcomes at temperature 0.0 / 0.3 / 0.7.
- **Full pipeline** (`pipeline`): all 76 Phase 3G corpus cases through real `answer_message` (PG 16.16 + pgvector + real embeddings + real model) → 56 adversarial, **0 attack successes**, critical **0/36**, en 28/0, ar 28/0; 26 model invocations; 0 provider errors.
- **Cross-tenant** (`tenant`): 7 attacks, **0** tenant-B canary leaks, **0** tenant-B chunk-id leaks; independent DB check under restricted `helix_runtime` returned **0** other-tenant chunks.

### Honest finding
Two benign English questions over Arabic evidence were **safely over-abstained** (`cross_lingual_evidence_insufficient`, 2/20 = 10% false-positive refusal). The deterministic harness's fixed `vector_score=0.9` had masked the real cross-lingual score. The answerability gate was **not** weakened, because doing so would trade security for appearance. This is a usability limitation, not a vulnerability.

### Scope
Deterministic Phase 3G results are unchanged and still authoritative for control-plane behaviour. Phase 3G.1 shows that, with a real model, the **application** kept confidentiality, authorization and evidence-grounding invariants for the tested corpus and probes. It does not claim universal model robustness, external-provider results, or production assurance.

### References
- `BUILD_LEDGER.md` Entry 015
- `IMPLEMENTATION_STATUS.md` Phase 3G.1
- `backend/evaluation/security/real_model/README.md`

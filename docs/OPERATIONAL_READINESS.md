# Operational Readiness Checklist (Phase 3E.1)

A production deployment checklist. **Checking these locally does NOT equal a
verified live production deployment.** No production target is configured in
this repository; nothing is claimed live. See `docs/DEPLOYMENT.md`.

## Application
- [ ] `alembic upgrade head` run; `alembic current` == `217a8c4f0e1c`; `alembic heads` single.
- [ ] **Startup succeeds** (uvicorn; `app.main:app`).
- [ ] **Production settings validate** (`ENVIRONMENT=production` + `_production_guardrails`; `python -c` construct `Settings` or app start; invalid → fail fast).
- [ ] **DEBUG disabled** (`DEBUG=false`; production rejects `DEBUG=true`).
- [ ] **ENVIRONMENT=production** explicitly (cannot silently default to development; `_DEFAULT` `development` rejected by prod guardrails + production checks).
- [ ] **OpenAPI/docs disabled or restricted** (`openapi_url`/`docs_url`/`redoc_url` `None` in production).
- [ ] **Security headers enabled** (CSP,`nosniff`,`DENY`,`no-referrer`,`Permissions-Policy`,HSTS https+prod).
- [ ] **CORS explicit trusted origins** (`BACKEND_CORS_ORIGINS`, no `*`, production rejects `*`; `_cors_origins` drops `*`).
- [ ] `MAX_REQUEST_BYTES` + `MAX_UPLOAD_BYTES`.
- [ ] **No `unsafe-eval`; `htmx.config.allowEval=false`; CSP browser-tested.**

## Database
- [ ] **PostgreSQL 16.16.** **pgvector 0.8.7.**
- [ ] `CREATE EXTENSION vector` (alembic `801251257afd`); verified.
- [ ] `DATABASE_URL=postgresql+asyncpg://…` (asyncpg; required in production; not localhost/`postgres:postgres` default).
- [ ] **Alembic migration head current** (`217a8c4f0e1c`; no `stamp`; `docs/RLS_ROLLBACK.md` + `docs/POSTGRESQL_ROLLBACK_RUNBOOK.md`; disposable backup).
- [ ] **helix_runtime restricted** `NOLOGIN NOSUPERUSER NOBYPASSRLS NOREPLICATION`; no membership; `SET ROLE`; verified.
- [ ] **RLS enabled on all ten** (`users,customers,conversations,documents,document_chunks,approvals,audit_events,interactions,support_cases,refresh_tokens`); `relrowsecurity=t`+`relforcerowsecurity=t`; `tenant_isolation`.
- [ ] **Cross-tenant isolation verified** (restricted role SELECT/INSERT/UPDATE/DELETE; missing context; pooled; Phase 3D.1A; `test_rls_integration`).
- [ ] **DB not publicly exposed**; internal network.

## Redis
- [ ] **Production `REDIS_URL`** (internal host; not localhost in production; `_production_guardrails`).
- [ ] **`THROTTLE_ACCOUNT_KEY_SECRET`** ≥32, not placeholder, not empty (production rejects).
- [ ] **`THROTTLE_REDIS_FAILURE_POLICY=fail_closed`** explicitly; production rejects `fail_open`; **no silent local-only fallback**.
- [ ] **Distributed login throttling operational** (`check_*`, HMAC keys; `verify_redis_available` startup fatal in production; `_handle_redis_failure`).
- [ ] `MAX_FAILED_LOGINS`,`LOCKOUT_MINUTES`,`THROTTLE_*`. Redis not publicly exposed; auth/TLS recommended.

## Network
- [ ] **HTTPS termination**; HTTP→HTTPS; `X-Forwarded-Proto=https`; **HSTS https+prod.**
- [ ] **Trusted proxy** `TRUSTED_PROXY_IPS`; restrict `real_ip`/`set_real_ip_from`.
- [ ] **Health endpoint exposure controlled** (`/api/v1/health*`,`/health/database`,`/health/redis` sanitized; restrict to internal; no `/metrics` in app). Liveness/readiness still operational.
- [ ] **Database + Redis not publicly accessible**; `127.0.0.1` api + reverse proxy.
- [ ] External **reverse proxy required** (`docs/REVERSE_PROXY.md`, examples).

## Secrets
- [ ] **No credentials in tracked config**; `.env`,`.env.*`,`!.env.example`,`*.dump`,`*.key`,`*.pem`,`secrets/` ignored; no real `.env` committed.
- [ ] **Production secrets via protected mechanism**: real env / process-manager injection / protected `.env` in backend CWD; **`${VAR:?}` in `docker-compose.prod.yml`**; no usable defaults; production rejects placeholder/short `SECRET_KEY` + `THROTTLE_ACCOUNT_KEY_SECRET`.
- [ ] `SECRET_KEY`,`DATABASE_URL`,`REDIS_URL`,`THROTTLE_ACCOUNT_KEY_SECRET`,`POSTGRES_PASSWORD`,`REDIS_PASSWORD`,... generated `secrets.token_urlsafe(48)`.
- [ ] **Secret rotation procedure** (`docs/CREDENTIAL_HYGIENE.md`,`docs/DEPLOYMENT.md`); no value in output; no history rewrite; rotate if real credential found.
- [ ] **`.env` excluded from Git**; `git diff --cached`; **Gitleaks** scan.

## Not claimed
No live production verification; PM2 N/A; no Prometheus/metrics; no global distributed rate limiting; no distributed tracing (Phase 3F).

## Phase 3F additions

- Metrics: `/metrics` enabled + token/proxy-protected; no identity labels; bounded cardinality.
- Rate limiting: `API_RATE_LIMIT_ENABLED=true` in prod with Redis + `fail_closed`; trusted proxies configured; login throttle independent.
- Resilience: `CIRCUIT_BREAKER_ENABLED` decision documented; Ollama/embedding/chat covered; retries idempotent-only.
- Telemetry: `OTEL_ENABLED` opt-in; `OTLP_ENDPOINT` + auth headers via secret manager; **external collector not deployed/verified**; local collector test only.
- CSP: nonce-based; no `unsafe-inline`; no `unsafe-eval`; browser verified.
- Remaining: real production Redis/collector, `/metrics` proxy restriction, alerting rules/dashboards (not built), modal full browser E2E.

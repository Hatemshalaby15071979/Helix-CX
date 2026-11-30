# Helix-CX Controlled Release Package (Phase 11)

This package is reproducible handoff material. It contains no secrets and does not
authorize deployment. Evidence was collected on 2026-11-30.

## 1. Verified runtime versions
- Python 3.14.4 (development venv); container base `python:3.11-slim-bookworm`.
- PostgreSQL 17 (`helix-pg`, isolated DBs), pgvector available.
- Redis 7-alpine (disposable container for tests).
- Ollama 0.40.16 with `nomic-embed-text:latest` and `qwen3.5:9b-heretic` (development provider).
- Selenium 4.54 + Chrome 158 for browser E2E; axe-core 4.10.2 vendored.

## 2. Environment-variable inventory (80 settings in `app.core.config.Settings`)
**Secrets (operator-generated; never in repo):**
`SECRET_KEY`, `TENANT_CONTEXT_HMAC_SECRET`, `THROTTLE_ACCOUNT_KEY_SECRET`, `METRICS_AUTH_TOKEN`, `OTLP_ENDPOINT` (if auth headers), `DATABASE_URL`, `REDIS_URL`, `POSTGRES_USER/PASSWORD/DB` (compose), `REDIS_PASSWORD` (compose).

**Core:** `ENVIRONMENT=production`, `DEBUG=false`, `API_V1_STR=/api/v1`, `PROJECT_NAME`, `DEFAULT_TENANT_ID`, `HOST`, `PORT`.

**Providers/models:** `OLLAMA_BASE_URL`, `EMBEDDING_MODEL=nomic-embed-text:latest`, `CHAT_MODEL=qwen3.5:9b-heretic`, `CHAT_PROBE_ON_STARTUP=true`, `EMBEDDING_PROBE_ON_STARTUP=true`, `EMBEDDING_DIMENSIONS=768`, `EMBEDDING_TIMEOUT_SECONDS`, `EMBEDDING_BATCH_SIZE`, `EMBEDDING_NORM_TOLERANCE`.

**Security/session:** `JWT_ALGORITHM=HS256`, `ACCESS_TOKEN_EXPIRE_MINUTES=30`, `REFRESH_TOKEN_EXPIRE_DAYS=7`, `MAX_FAILED_LOGINS`, `LOCKOUT_MINUTES`, `TRUSTED_PROXY_IPS`, `BACKEND_CORS_ORIGINS`, `CSP_NONCE_ENABLED=true`, `CSP_REPORT_ONLY=false`, `MAX_REQUEST_BYTES`.

**Throttling/rate limits:** `THROTTLE_*`, `API_RATE_LIMIT_*`, `ENABLE_PROGRESSIVE_LOCKOUT`, `MAX_LOCKOUT_MINUTES`.

**Observability/resilience:** `METRICS_ENABLED`, `METRICS_REQUIRE_AUTH`, `CIRCUIT_BREAKER_*`, `OTEL_*`, `OTLP_*`.

**Voice (disabled until providers configured):** `VOICE_ENABLED=false`, `VOICE_STT_PROVIDER=disabled`, `VOICE_TTS_PROVIDER=disabled`, `VOICE_STT_URL`, `VOICE_TTS_URL`, `VOICE_STT_MODEL`, `VOICE_TTS_MODEL`, `VOICE_TTS_VOICE`, `VOICE_MAX_AUDIO_BYTES`, `VOICE_MAX_UTTERANCE_SECONDS`, `VOICE_SILENCE_THRESHOLD_MS`, `VOICE_NO_SPEECH_TIMEOUT_SECONDS`, `VOICE_IDLE_TIMEOUT_SECONDS`, `VOICE_SESSION_TIMEOUT_SECONDS`, `VOICE_TICKET_TTL_SECONDS=30`, `VOICE_STORE_AUDIO=false`, `VOICE_TRANSCRIPT_RETENTION_DAYS=30`, `VOICE_DATA_REGION`, `VOICE_PROVIDER_RETENTION_POLICY`.

Safe example values and detailed descriptions: `docs/PHASE_8_OPERATIONS_RUNBOOK.md` §2.

## 3. Dependency and lockfile verification
- `backend/uv.lock` present (3116 lines, lock version 1, Python >=3.11).
- `backend/pyproject.toml` includes runtime and `dev` extras (pytest, Selenium, axe assets vendored).
- Container build installs from `pyproject.toml` (`pip install -e .`).

## 4. Container build verification (local only; no push)
Command: `docker build -q -t helix-cx:phase11-local .`
Result: **success** (image id `sha256:1c8cb9c14cd...`).
Verified with `docker image inspect` / `docker run`:
- `Config.User = appuser`, runtime `uid=1000` (non-root).
- HEALTHCHECK targets `http://127.0.0.1:8000/api/v1/health`.
- Required runtime assets present: `templates/base.html`, `static/js/helix.js`,
  `alembic/versions/a1b2c3d4e5f6_p10_dispatch_rls_grants.py`.
A successful build is **not** deployment-tested evidence.

## 5. Production Compose validation
Command: `docker compose -f docker-compose.prod.yml config --quiet` with safe placeholder values
(no real secrets). Result: **valid**.
Required interpolation variables: `POSTGRES_USER/PASSWORD/DB`, `DATABASE_URL`, `REDIS_URL`,
`REDIS_PASSWORD`, `SECRET_KEY`, `THROTTLE_ACCOUNT_KEY_SECRET`, `TENANT_CONTEXT_HMAC_SECRET`,
`BACKEND_CORS_ORIGINS`, `TRUSTED_PROXY_IPS`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`,
`EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`, `ACCESS_TOKEN_EXPIRE_MINUTES`,
`REFRESH_TOKEN_EXPIRE_DAYS`, `JWT_ALGORITHM`, `MAX_REQUEST_BYTES`, `OTLP_ENDPOINT`.

## 6. Database migration instructions
- Use migration/admin credential; runtime role must be NOSUPERUSER/NOBYPASSRLS.
- `DATABASE_URL=<admin-url> alembic upgrade head`
- Expected head: `a1b2c3d4e5f6`.
- Verified fresh DB migration: head `a1b2c3d4e5f6`, 4 checkpoint tables,
  `tenant_isolation_resume_dispatches` policy present.
- Verified isolated downgrade/upgrade round trip of `a1b2c3d4e5f6`.
- Rollback: `alembic downgrade <revision>` with admin credential; HMAC secret rotation
  required after rolling back HMAC-related migrations.

## 7. Redis prerequisites
- Dedicated Redis with auth; configure `REDIS_URL`; fail-closed on outage for throttling.
- Health endpoint reports `unhealthy/redis disconnected` without leaking details.
- Verified with real Redis 7 container.

## 8. TLS / reverse proxy
- TLS terminated at proxy; trusted proxy IPs configured; forwarded headers only from them.
- WebSocket Upgrade/Connection headers forwarded; `BACKEND_CORS_ORIGINS` reused for WS Origin checks.
- `/metrics` protected (`METRICS_REQUIRE_AUTH=true`).

## 9. Health verification
`GET /api/v1/health` (liveness), `/health/database`, `/health/redis`, `/metrics` (auth).
All verified against isolated PG/Redis in regression suites.

## 10. Backup and recovery
- Encrypted PostgreSQL backups (including checkpoint/outbox tables, RLS policies and verifier function).
- Restore rehearsal performed only in isolated DBs; production restore remains an operator task.

## 11. Logging and monitoring
- Structured JSON logs with request ids and sensitive-value redaction.
- Grafana definitions: `backend/ops/monitoring/grafana-multi-agent-dashboard.json`,
  `grafana-voice-dashboard.json`; alerts: `alerts-multi-agent.yml`.

## 12. Security preflight / rollback / post-deployment verification
See `docs/PHASE_11_CONTROLLED_RELEASE_HANDOFF.md` preflight table and
`docs/PHASE_8_OPERATIONS_RUNBOOK.md` §§9–13. Rollback procedure documented;
post-deployment verification requires operator action (health, auth workflow, approval,
voice state, metrics/alerts).

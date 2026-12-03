# Deployment Architecture & Production Secret Injection

## Actual deployment (from repository evidence)

- **Container:** `backend/Dockerfile` → `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2`.
- **Orchestration:** `backend/docker-compose.yml` (`db`, `api`, `redis`, `ollama`, `pgadmin`); env `${VAR:-default}`; `postgresql+asyncpg://`; `ENVIRONMENT=development` default. **No CI/CD `.github/workflows`, no systemd, no PM2.**
- **PostgreSQL:** app requires asyncpg; RLS applied by Alembic `217a8c4f0e1c`; `helix_runtime` restricted; **PostgreSQL 16.16 + pgvector 0.8.7** verified on disposable infra. Compose `db` image `pgvector/pgvector:15-pg15` (not prod-verified; production should use PG16.16+pgvector0.8.7).
- **Redis:** `REDIS_URL`; production startup `verify_redis_available` fatal; `THROTTLE_REDIS_FAILURE_POLICY=fail_closed`.
- **LLM:** `OLLAMA_BASE_URL`, `EMBEDDING_MODEL`, `CHAT_MODEL`, `EMBEDDING_DIMENSIONS=768`; production startup probes fatal.

## PM2 applicability — NOT APPLICABLE / NOT EVIDENCED

**No `ecosystem.config.cjs`, no `backend/runtime/pm2/ecosystem.config.cjs`, no `pm2` in this repository.** Phase 3D.1A could not verify PM2 secrets management; **not claiming PM2 integration.** If PM2 is used, it is **a separate deployment configuration outside this repo**; audit its `env`/`env_file` there. The app does not require PM2; `uvicorn` + container/compose or any process manager works. **Production injection is documented, not claimed operational.**

## Production secret injection (choose one; secrets never tracked)

1. **Real OS environment variables** (recommended): `SECRET_KEY`, `THROTTLE_ACCOUNT_KEY_SECRET`, `DATABASE_URL`, `REDIS_URL`, `POSTGRES_PASSWORD`, `OLLAMA_*`, telemetry creds. Real env **overrides** `.env`. `ENVIRONMENT=production`, `DEBUG=false`, `THROTTLE_REDIS_FAILURE_POLICY=fail_closed`, non-localhost Redis, non-`*` `BACKEND_CORS_ORIGINS`.
2. **Process-manager injection** (PM2 `env`, systemd `Environment=`, compose `environment`, K8s `secret`, etc.) — **not evidenced in this repo.**
3. **Protected `.env`** in the **actual backend working directory** (`env_file=".env"` CWD; **root `.env` not read**; `chmod 600`; never committed; `backend/.env` gitignored). Use `backend/.env.example` as the backend settings template. The root `.env.example` is a deployment reference and is not loaded by the backend. Production Compose reads the invoking process environment or an explicitly supplied Compose env file. **Real `.env` values are not committed.**

Generate `SECRET_KEY`/`THROTTLE_ACCOUNT_KEY_SECRET` ≥32 chars `secrets.token_urlsafe(48)`. Production `Settings` rejects placeholders/short/empty/localhost/`*`/`fail_open`. **No working password in docs.**

## `.env` loading

`SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=False)`. `.env` resolved against **process CWD**. Real environment variables take **precedence**. `.env.example` tracked; `.env`/`.env.*` ignored (`!.env.example`).

## Rollback / RLS

See `docs/RLS_ROLLBACK.md`, `docs/POSTGRESQL_ROLLBACK_RUNBOOK.md`. `alembic upgrade head`, `alembic downgrade e612000dd64e`, `alembic current`, `alembic heads`. Disposable + backup. Not production.

## Security hardening

See `docs/SECURITY_HARDENING.md`, `docs/CREDENTIAL_HYGIENE.md`, `docs/CDN_SUPPLY_CHAIN.md`, `backend/SECURITY_FINDINGS.md`. **Not claiming production-ready.**


## Phase 3E.1 update

- **Actual startup:** `backend/Dockerfile` `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2`; `WORKDIR /app`; `ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1`; non-root `appuser`; **`templates/` + `static/` copied**; `python-docx`,`pdfminer.six`,`jinja2` declared; **Dockerfile HEALTHCHECK + compose use `/api/v1/health` (not `/health`)**. **Docker image built + started + `/api/v1/health`/`/static`/`/login` verified locally; NOT claiming live production.**
- **Production Compose:** `backend/docker-compose.prod.yml` (separate; not dev `docker-compose.yml`). **No PM2.** `ENVIRONMENT=production`,`DEBUG=false`. **`${VAR:?}` required** for `SECRET_KEY`,`THROTTLE_ACCOUNT_KEY_SECRET`,`DATABASE_URL`,`REDIS_URL`,`POSTGRES_PASSWORD`,`REDIS_PASSWORD`,`BACKEND_CORS_ORIGINS`,`POSTGRES_USER`. `THROTTLE_REDIS_FAILURE_POLICY=fail_closed`. `REFRESH_TOKEN_EXPIRE_DAYS` (fixed `REFRESH_TOKEN_EXPIRE_MINUTES` mismatch). `EMBEDDING_DIMENSIONS`. `TRUSTED_PROXY_IPS`. `MAX_REQUEST_BYTES`. No public db/redis/ollama/pgadmin; api `127.0.0.1:8000`; `networks internal`.
- **PG16.16+pgvector0.8.7** production; pinned `pgvector/pgvector@sha256:484e8380…`; **NEW `postgres16_data`**; **do NOT attach PG15 `postgres_data`**; logical backup/restore PG15→PG16. **DB image `postgresql+asyncpg`.**
- **`postgresql-15-pgvector` removed** from API image (pgvector created in DB by alembic).
- **Production Settings hardening:** `ENVIRONMENT=production` rejects `DEBUG`,`*`CORS,placeholder/short `SECRET_KEY`,empty/short `THROTTLE_ACCOUNT_KEY_SECRET`,`fail_open`,localhost Redis, **`DATABASE_URL` missing / `postgres:postgres@` / default / loopback**, not silently development.
- **`OTLP_ENDPOINT` APPLICABLE:** `config.py` reads `OTLP_ENDPOINT` and the `OTEL_*` settings; tracing is active only when `OTEL_ENABLED=true` (default false).
- **HTTPS + reverse proxy REQUIRED**; `docs/REVERSE_PROXY.md` + `ops/reverse-proxy/*.example`.
- **CSP `unsafe-inline`, no `unsafe-eval`, `allowEval=false`; real Chromium tested.** `docs/CSP_HTMX_BROWSER_TEST.md`.
- **`docs/OPERATIONAL_READINESS.md`.**


## Deployment architecture (Mermaid; factual; not a live verified deployment)

```mermaid
flowchart TB
  client[Client browser / API consumer] -->|HTTPS| proxy[Reverse proxy<br/>HTTPS termination + HTTP→HTTPS<br/>X-Forwarded-Proto + trusted proxy<br/>size/timeouts + restricted /health*<br/>EXAMPLE only, not deployed]
  proxy -->|http 127.0.0.1:8000| api[API container<br/>uvicorn app.main:app<br/>ENV=production DEBUG=false<br/>non-root appuser; /app; templates+static;<br/>python-docx pdfminer.six jinja2]
  api -->|asyncpg postgresql+asyncpg| db[(PostgreSQL 16.16<br/>pgvector 0.8.7<br/>Alembic 217a8c4f0e1c<br/>RLS 10/10 helix_runtime<br/>internal only; NEW PG16 volume)]
  api -->|redis| redis[(Redis 7<br/>internal only; auth/TLS recommended;<br/>fail_closed; HMAC keys)]
  api -->|HTTP| ollama[Ollama<br/>internal only; optional profile;<br/>EMBEDDING_DIMENSIONS=768]
  api -.secrets.-> secrets[Protected env injection<br/>real env / process-manager / protected .env<br/>NOT tracked; `${VAR:?}` prod compose]
  db -.alembic.-> mig[alembic upgrade head<br/>217a8c4f0e1c; e612000dd64e rollback]
  api -.logs.-> logging[structlog-style JSON logging<br/>redacted; X-Request-ID; no secrets]
  api -.health.-> proxy
  api -.health.-> health[/api/v1/health + health/database + health/redis<br/>sanitized; restricted; no /metrics/]
  note_pm2[NOT APPLICABLE: no PM2 in repo]
```

**Not shown/deployed:** PM2 (not applicable), pgAdmin (dev only, not prod), Prometheus `/metrics` (Phase 3F), CI/CD (none), systemd (none), actual production domain (not invented), live production verification.

## Phase 3F deployment notes

- `/metrics` is **auth-gated** (`METRICS_AUTH_TOKEN`, `X-Metrics-Token`) and must additionally be restricted to the internal network at the reverse proxy. Never public.
- `API_RATE_LIMIT_ENABLED=true` + `API_RATE_LIMIT_FAILURE_POLICY=fail_closed` in `docker-compose.prod.yml`; requires Redis. No local fallback.
- `OTEL_ENABLED=false` by default; to enable set `OTLP_ENDPOINT` + optional headers via env/secret injection; **no collector is deployed by this repo**; export only verified against a local fake collector test.
- CSP nonce enabled by default; `CSP_REPORT_ONLY` for staged rollout; `Cache-Control: no-store` on HTML responses.
- New deps justified: `prometheus-client`, OTel SDK/exporter/instrumentations (see pyproject).

## Production migrations (separate deploy step)

Migrations are **not** run by the application or by `docker-compose.prod.yml`.
The `api` container starts with the runtime credential, which cannot perform
DDL. Run Alembic once per release, with the **migrator** credential, before
starting or updating `api`:

```bash
DATABASE_URL=postgresql+asyncpg://<migrator>@<host>:5432/<db> alembic upgrade head
```

- Full procedure, role separation and post-migration verification:
  `docs/PHASE_4_2_PRODUCTION_ROLLOUT_RUNBOOK.md` section 4.
- **Preflight:** run `scripts/preflight_db.sh` (with `DATABASE_URL` set to the
  migrator DSN) before `alembic upgrade head`. It checks connectivity, the
  `helix_runtime` role and its safety attributes, and pgvector/pgcrypto
  availability, and exits non-zero with a readable error.
- **Role bootstrap prerequisite:** the production runtime role `helix_runtime`
  must exist before migrating. Migration `217a8c4f0e1c` creates it as `NOLOGIN`
  if absent; production needs a `LOGIN` runtime role provisioned by the operator
  (see the role table in the runbook). If the role is missing when the later
  migrations run, they abort with
  `required PostgreSQL role "helix_runtime" does not exist`.
- `helix_runtime_test` is test-only. Migrations never create it and only grant
  to it when it already exists.
- Rollback: `docs/RLS_ROLLBACK.md`, `docs/POSTGRESQL_ROLLBACK_RUNBOOK.md`.
- `backend/docker-compose.prod.yml` documents this in its header and
  intentionally does **not** add an auto-migration service.

## Model pre-pull (deploy step)

The chat and embedding models must exist on the provider **before** the API
starts. In production the startup probes are fatal: a missing model means every
answer fails with `provider_unavailable` and the process refuses to serve.

Pre-pull both models named by `CHAT_MODEL` and `EMBEDDING_MODEL`:

```bash
docker compose -f docker-compose.prod.yml --profile ollama exec ollama \
  ollama pull "${CHAT_MODEL:-qwen3.5:9b-heretic}"
docker compose -f docker-compose.prod.yml --profile ollama exec ollama \
  ollama pull "${EMBEDDING_MODEL:-nomic-embed-text:latest}"
```

Do this once per model version, after the provider is up and before `api`
starts. `CHAT_PROBE_ON_STARTUP` / `EMBEDDING_PROBE_ON_STARTUP` stay `true`; do
not disable them to work around a missing model.

## G15 — Tenant HMAC secret provisioning and rotation

The tenant-isolation verifier (`app.current_tenant_id()`) signs tenant ids with
`TENANT_CONTEXT_HMAC_SECRET`. The migration stores the key in
`app.tenant_auth_secret` (no grants to runtime roles). Older revisions fell
back to a **public development key** when the variable was unset; any database
that ever ran the old migration without the variable must be treated as
**compromised** until the secret is rotated, because anyone knowing the public
key can mint a valid tenant token and bypass RLS tenant isolation.

1. Generate the key in the operator's secret manager (never in the repo, image
   or shell history file):
   `openssl rand -hex 32`
2. Store it as `TENANT_CONTEXT_HMAC_SECRET` in the secret manager. Only the
   migration/operations role and the application runtime may read it; the
   application role is denied direct table access by migration `f4d2a1e6b3c8`.
3. Export it to both the migration process and the application process. The
   head revision `b2c3d4e5f6a7` refuses to upgrade without it, rejects
   placeholders, keys shorter than 32 bytes and the public dev key, and also
   inspects the stored value. `scripts/preflight_db.sh` repeats these checks.
4. If a database already stores the public dev key, rotate it on a throwaway
   copy first, then in the target during an approved change:
   `DATABASE_URL=<admin-dsn> TENANT_CONTEXT_HMAC_SECRET="$(openssl rand -hex 32)" scripts/rotate_tenant_secret.sh`
   The script prints the previous key's *state* (never its value). All existing
   `app.tenant_token` values minted under the old key stop verifying; clients
   must re-establish sessions/requests so the app re-mints tokens. No forced
   password reset is involved.
5. Production startup additionally checks, through the non-superuser runtime
   role, that a token minted with the public dev key is rejected. If it is
   accepted, startup fails closed with an actionable error.
6. The test-only hatch `HELIX_ALLOW_DEV_TENANT_SECRET=1` exists solely for
   throwaway test databases and is rejected when `ENVIRONMENT=production`. It
   is not set in `docker-compose.prod.yml` or the production image.


## Retention service (G7 + R1-D loop mode)

The voice-retention purge can run as a one-shot job **or** a continuous service.

```bash
# one-shot (scheduler/cron):
python -m app.services.retention
# continuous loop (R1-D): 1h default interval +/-10% jitter, clean SIGTERM, advisory lock:
python -m app.services.retention --loop
```

- Interval: `RETENTION_LOOP_INTERVAL_SECONDS` (default `3600`, 1h). Jitter +/-10%.
- Liveness heartbeat: set `RETENTION_HEARTBEAT_FILE`; the service writes
  `{last_successful_run, status, retention_days}` after each run. The
  `retention` compose service healthcheck fails if the last successful run is
  older than **2x interval**. The service is a `restart: unless-stopped`
  member of `docker-compose.prod.yml` and `docker-compose.smoke.yml`.
- Retention days: `VOICE_TRANSCRIPT_RETENTION_DAYS` must be **>=1**, or **0**
  with a non-empty `RETENTION_WAIVER_REASON` (logged at startup; production
  guardrail). Misconfiguration refuses to start.
- Audio: `VOICE_STORE_AUDIO=false` by default. Production may enable it only
  with `VOICE_STORE_AUDIO=true` + an absolute `VOICE_AUDIO_STORAGE_ROOT`
  (legacy alias `VOICE_AUDIO_STORAGE_DIR`); **privacy sign-off required** before
  storing recordings of real people.
- SIGTERM / SIGINT trigger a clean stop after the current run; no half-written
  deletes are left unaccounted. The advisory lock makes a second instance a
  no-op.

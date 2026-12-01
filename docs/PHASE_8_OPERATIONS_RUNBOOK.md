# Helix-CX Operations Runbook (Phase 8)

This runbook describes operator actions only. No deployment is performed by the codebase.

## 1. Environment preparation
- Python 3.14 virtualenv from `backend/pyproject.toml` (`pip install -e ".[dev]"` for test tooling).
- PostgreSQL with `pgvector` available; Redis; Ollama-compatible LLM/embedding endpoint (or configured provider).
- Optional STT/TTS HTTP endpoints with documented data-handling policy.
- Reverse proxy terminating TLS in front of the FastAPI application.

## 2. Required configuration variables (safe examples only)
| Variable | Purpose | Safe example | Notes |
|---|---|---|---|
| `ENVIRONMENT` | Runtime mode | `production` | Enables strict startup validation |
| `DEBUG` | Debug UI/errors | `false` | Must be false in production |
| `SECRET_KEY` | JWT/session signing | `<generated-40+-char-secret>` | Generate with `secrets.token_urlsafe(48)`; never commit |
| `DATABASE_URL` | Main SQLAlchemy engine | `postgresql+asyncpg://app:<pwd>@db.internal:5432/helix` | Non-superuser runtime role |
| `REDIS_URL` | Throttling/rate limits | `redis://redis:6379/0` | Fail-closed on outage |
| `TENANT_CONTEXT_HMAC_SECRET` | Tenant-context HMAC key (hex, ≥32 bytes) | `<generated-hex>` | Must match DB verifier secret; rotate with care |
| `THROTTLE_ACCOUNT_KEY_SECRET` | Login throttle HMAC | `<generated-40+-char-secret>` | Required in production |
| `OLLAMA_BASE_URL` | LLM/embedding endpoint | `https://ollama.internal:443` | Provider must be reachable |
| `CHAT_MODEL`, `EMBEDDING_MODEL` | Model identifiers | from provider | Verify with startup probe |
| `BACKEND_CORS_ORIGINS` | Allowed browser origins | `["https://cx.example.com"]` | Also used for WS Origin checks |
| `TRUSTED_PROXY_IPS` | Proxy IPs/CIDRs | `["10.0.0.0/8"]` | Only if behind a trusted proxy |
| `VOICE_ENABLED` | Enable voice endpoints | `false` until providers ready | Production requires STT+TTS configured |
| `VOICE_STT_PROVIDER`, `VOICE_TTS_PROVIDER` | Provider ids | `http` / `disabled` | `disabled` fails closed |
| `VOICE_STT_URL`, `VOICE_TTS_URL` | HTTPS provider endpoints | `https://stt.internal` | No credentials in URLs |
| `VOICE_STT_MODEL`, `VOICE_TTS_MODEL`, `VOICE_TTS_VOICE` | Provider model/voice ids | from provider | Validated config |
| `VOICE_DATA_REGION`, `VOICE_PROVIDER_RETENTION_POLICY` | Data-handling declarations | `eu`, `no-retention` | Required when voice enabled |
| `VOICE_TICKET_TTL_SECONDS` | Single-use WS ticket lifetime | `30` | Bounded 5–120 |
| `VOICE_STORE_AUDIO` | Raw audio persistence | `false` | Keep false unless explicitly authorised |
| `VOICE_TRANSCRIPT_RETENTION_DAYS` | Transcript retention | `30` | Transcripts live in message store |
| `CSP_NONCE_ENABLED`, `CSP_REPORT_ONLY` | CSP behaviour | `true`, `false` | CSP uses per-request nonce |
| `API_RATE_LIMIT_ENABLED`, `API_RATE_LIMIT_*` | Rate limits | see config | Fail-closed policy recommended |
| `OTEL_ENABLED`, `OTLP_ENDPOINT` | Tracing | `false`, `""` | Optional collector |
| `METRICS_ENABLED`, `METRICS_REQUIRE_AUTH` | Prometheus endpoint | `true`, `true` | Protect `/metrics` |

Never place secrets in docs, URLs, query strings, templates, static assets, or client-side storage.

## 3. Database provisioning and migration
1. Create role `helix_runtime` (`NOLOGIN NOSUPERUSER NOBYPASSRLS`) for application use; create a separate migration/admin identity.
2. Grant DML only; keep protected tables owned by the admin role. HMAC verifier function must be `SECURITY DEFINER` owned by admin with locked `search_path`.
3. Apply migrations in order with the **migration** credential:
   `DATABASE_URL=<migration-url> alembic upgrade head`
   Chain includes HMAC tenant context, approval binding, ResumeDispatch outbox, voice sessions, voice connection tickets, and Phase 9 outbox RLS (`f2a3b4c5d6e7`). Expected head: `a1b2c3d4e5f6` (Phase 10 adds runtime DML/function grants for the RLS-protected outbox).
4. Verify: RLS + FORCE RLS on tenant tables; `SELECT rolname, rolsuper, rolbypassrls FROM pg_roles ...` shows runtime role safe; startup preflight passes.

## 4. Redis provisioning
- Dedicated Redis instance; configure `REDIS_URL`. Application fails closed on Redis outage for throttling; health endpoint reports `unhealthy/redis disconnected` without leaking connection details.
- Monitor connection errors via `redis_connection_errors_total`.

## 5. Application startup
```
cd backend
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers <n>
```
Startup validates provider probes (fatal in production), Redis, DB role, HMAC verifier, and strict checkpointer credentials. Startup failures are deliberate fail-closed events — inspect logs, do not disable checks.

## 6. Reverse proxy and TLS
- Terminate TLS at the proxy; forward `X-Forwarded-Proto`/`X-Forwarded-For` only from `TRUSTED_PROXY_IPS`.
- Allowlist browser origins via `BACKEND_CORS_ORIGINS` — reused for WebSocket Origin validation.
- Proxy must forward `Upgrade`/`Connection` headers for WebSocket voice sessions.
- Never expose `/metrics` publicly without auth (`METRICS_REQUIRE_AUTH=true`).

## 7. WebSocket configuration
- Browser clients obtain a short-lived, single-use ticket via `POST /api/v1/voice/connection-ticket` over authenticated HTTPS; ticket is bound to tenant, actor, session and conversation, hashed at rest, expires in `VOICE_TICKET_TTL_SECONDS`.
- WS URL carries only `?ticket=<opaque>`; no JWT in query strings. Production rejects origins outside `BACKEND_CORS_ORIGINS`.
- Reconnection fetches a fresh ticket; consumed/expired tickets are rejected.

## 8. Health verification
- `GET /api/v1/health` — liveness.
- `GET /api/v1/health/database` — DB connectivity (no internals exposed).
- `GET /api/v1/health/redis` — Redis connectivity.
- `GET /metrics` — Prometheus (authenticated).
- Structured JSON logs include request ids; secrets are redacted.

## 9. Troubleshooting
| Symptom | Check |
|---|---|
| Startup fails "role unsafe" | Runtime DB role superuser/bypassrls; use non-privileged role |
| Startup fails HMAC validation | Secret mismatch between config and DB verifier; verifier ownership/search_path |
| Login 401 | SECRET_KEY rotation invalidated cookies; stale token_version |
| CSRF 403 | Missing double-submit token or Secure cookie over plaintext HTTP (use HTTPS) |
| Voice disabled | `VOICE_ENABLED=false` or providers `disabled` — expected fail-closed state |
| WS rejected | Origin not in CORS allowlist; ticket expired/consumed; session closed |
| Approval stuck | Inspect `resume_dispatches` status/lease/retries; dispatcher worker logs |
| High escalation | Check answerability/conflict metrics and provider health |

## 10. Shutdown and recovery
- Stop accepting traffic, then SIGTERM uvicorn; lifespan closes checkpointer pool, dispatcher task and DB connections.
- On crash, restart normally: checkpoints and outbox recover pending approvals; voice tickets are short-lived and must be reissued.
- The outbox table is now tenant-RLS protected. The background dispatcher must run under a dedicated outbox role or set tenant context per claim; running it with a superuser bypasses RLS and is not an acceptable production design.
- Migration rollback: `alembic downgrade <revision>` with admin credential; review HMAC secret rotation after rollback.

## 11. Backup and restore
- Back up PostgreSQL (including `resume_dispatches`, checkpoints, tenant policies and verifier function) and Redis state if persistent.
- Restore to an isolated environment first; verify migrations at expected head, RLS/ownership, and health endpoints.
- Never back up secrets in plain text; store backups encrypted.

## 12. Security-sensitive operational procedures
- Rotate `SECRET_KEY`, `TENANT_CONTEXT_HMAC_SECRET`, `THROTTLE_ACCOUNT_KEY_SECRET` through the secret manager with coordinated restarts.
- HMAC rotation requires updating the DB verifier secret and app config atomically; mismatch fails closed.
- Restrict `/admin` to authorized roles; admin console displays status only — no secret editing in browser.
- Review audit events for approvals, escalations, voice sessions and failures.

## 13. Deployment preflight checklist
- [ ] Branch/HEAD reviewed; no unauthorized commit/push; dirty work understood.
- [ ] All secrets generated and injected; no placeholders; no secrets in repo/assets.
- [ ] Production config guardrails validated (non-local DB/Redis, HTTPS providers, data policy).
- [ ] Migrations applied with admin credential; `alembic current` at expected head.
- [ ] Runtime role NOSUPERUSER/NOBYPASSRLS; RLS+FORCE RLS verified; membership reviewed.
- [ ] HMAC verifier SECURITY DEFINER owned by admin; secret table unreadable by runtime.
- [ ] Redis reachable; rate-limit policy fail-closed.
- [ ] Provider probes healthy OR explicitly documented as disabled/unavailable.
- [ ] TLS terminated at proxy; trusted proxy configured; CORS allowlist finalized; WS Origin validated.
- [ ] Health endpoints and `/metrics` (authenticated) verified.
- [ ] Backup/restore rehearsed in isolated environment; rollback procedure reviewed.
- [ ] Monitoring/alerts imported (`backend/ops/monitoring/*.json`, `*.yml`) and verified.
- [ ] Regression suite passed on the exact deployable build.

Deployment remains an operator decision; this runbook does not authorize deployment.

## G15 — tenant HMAC secret operations

- Generate: `openssl rand -hex 32` (64 hex chars). Store in the secret manager
  as `TENANT_CONTEXT_HMAC_SECRET`; only the migration/ops and application roles
  may read it. Never commit it or place it in the image or a compose file.
- Before migrating: run `scripts/preflight_db.sh` with `DATABASE_URL` and the
  secret exported. It rejects an unset/placeholder/short/dev key and a stored
  value that equals the dev key or differs from the supplied key.
- Migration head `b2c3d4e5f6a7` repeats these checks; it makes no schema change.
- Rotation (approved change window): `DATABASE_URL=<admin-dsn>
  TENANT_CONTEXT_HMAC_SECRET="$(openssl rand -hex 32)" scripts/rotate_tenant_secret.sh`.
  Existing app tenant tokens stop verifying; re-establish sessions/requests.
  Any database that ever ran the old migration without the secret is treated
  as compromised until this rotation is completed.
- Production startup fails closed if the public dev key is accepted by
  `app.current_tenant_id()`; the error names the problem without printing the
  secret.
- Test-only escape hatch `HELIX_ALLOW_DEV_TENANT_SECRET=1` is for throwaway DBs
  only and is rejected under `ENVIRONMENT=production`.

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
3. **Protected `.env`** in the **actual backend working directory** (`env_file=".env"` CWD; **root `.env` not read**; `chmod 600`; never committed; `backend/.env` gitignored). Use `backend/.env.example` as template; **real `.env` values not committed.**

Generate `SECRET_KEY`/`THROTTLE_ACCOUNT_KEY_SECRET` ≥32 chars `secrets.token_urlsafe(48)`. Production `Settings` rejects placeholders/short/empty/localhost/`*`/`fail_open`. **No working password in docs.**

## `.env` loading

`SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=False)`. `.env` resolved against **process CWD**. Real environment variables take **precedence**. `.env.example` tracked; `.env`/`.env.*` ignored (`!.env.example`).

## Rollback / RLS

See `docs/RLS_ROLLBACK.md`, `docs/POSTGRESQL_ROLLBACK_RUNBOOK.md`. `alembic upgrade head`, `alembic downgrade e612000dd64e`, `alembic current`, `alembic heads`. Disposable + backup. Not production.

## Security hardening

See `docs/SECURITY_HARDENING.md`, `docs/CREDENTIAL_HYGIENE.md`, `docs/CDN_SUPPLY_CHAIN.md`, `backend/SECURITY_FINDINGS.md`. **Not claiming production-ready.**

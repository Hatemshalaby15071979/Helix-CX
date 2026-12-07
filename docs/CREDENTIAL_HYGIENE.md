# Credential Hygiene

## No real credentials in this repository

No production secret, database password, `SECRET_KEY`, JWT secret, Redis
credential, API key, AWS credential, GitHub token, private key, or telemetry
credential is committed. `backend/.env` is local + gitignored + untracked.
`.gitignore` protects `.env`, `.env.*`, `!.env.example`, `*.dump`, `*.key`,
`*.pem`, `secrets/`, `credentials.json`, etc. (root + `backend/.gitignore`).

## Tracked examples are not deployable

`backend/.env.example`, root `.env.example`, `backend/docker-compose.yml` use
unmistakable non-secret placeholders; `change-this-in-production` is in
`app.core.config.PLACEHOLDER_SECRETS` and **rejected in production**; empty
`THROTTLE_ACCOUNT_KEY_SECRET` **fails production validation**; `REPLACE_WITH_*`
are not real secrets; `localhost` dev URLs not production. **Never commit a
working password.**

## Known non-production historical strings (not rewritten)

- `backend/.env.example` previously committed `postgres:postgres@localhost`
  and `change-this-in-production`; **replaced** in current tracked file;
  history not rewritten; not production.
- Committed `BUILD_LEDGER.md` **Entry 009** contains `password: pg` for a
  **disposable** `helix-pg` `127.0.0.1:5433` test DB. Not production; not a
  real credential; **ledger not rewritten**; history not rewritten. *(R13-H:
  that database is now tainted for evidence purposes — hand-made grants and an
  altered `app.tenant_auth_secret` — see `docs/closure/evidence.md` §R13-H. The
  credential statement above still holds; do not reuse the instance.)*
- `docker-compose.yml` previously `ecc_secure_password` / `admin`; replaced;
  `ENVIRONMENT=development`.
- Gitleaks historical `generic-api-key` on empty `THROTTLE_ACCOUNT_KEY_SECRET=`
  = **false positive**.

## Generating real secrets (operator action; never paste into tracked files)

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # SECRET_KEY / THROTTLE_ACCOUNT_KEY_SECRET (>=32)
openssl rand -base64 48                                          # alternative
```

Inject via protected `.env` in backend CWD (`chmod 600`, never committed), or
shell-exported env, or process-manager secret injection. `SECRET_KEY`,
`THROTTLE_ACCOUNT_KEY_SECRET`, `DATABASE_URL`, `REDIS_URL`,
`POSTGRES_PASSWORD`, `PGADMIN_*`, `OLLAMA_*`, telemetry creds must come from a
secret manager in production. **Production env injection is documented; not
claimed operational in any target.**

## If an actual credential is discovered

Stop; identify location (not value); **rotate immediately**; remove from tracked
tree; note (history not rewritten silently); re-scan. **No actual production
credential was found in Phase 3E.**

## Phase 3E.1 production secret injection

- **Production Compose `docker-compose.prod.yml`**: `${VAR:?}` required for `SECRET_KEY`,`THROTTLE_ACCOUNT_KEY_SECRET`,`DATABASE_URL`,`REDIS_URL`,`POSTGRES_PASSWORD`,`REDIS_PASSWORD`,`POSTGRES_USER`,`BACKEND_CORS_ORIGINS`; no usable defaults; no hardcoded; `ENVIRONMENT=production DEBUG=false`.
- **Two supported mechanisms**: (1) Docker Compose environment injection (`environment` + `${VAR}` + process env / `--env-file`, or process-manager secret); (2) protected `.env` in actual backend working directory (`env_file=".env"`, CWD `/app`; `chmod 600`; not committed; **root `.env` not read**; real env overrides).
- **Secure generation**: `python3 -c "import secrets;print(secrets.token_urlsafe(48))"` / `openssl rand -base64 48`; `SECRET_KEY`,`THROTTLE_ACCOUNT_KEY_SECRET`,`POSTGRES_PASSWORD`,`REDIS_PASSWORD`,`DATABASE_URL` passwords. Never in tracked files; not printed; not in output.
- **Rotation**: `docs/OPERATIONAL_READINESS.md`,`docs/CREDENTIAL_HYGIENE.md`,`docs/DEPLOYMENT.md`; stop→generate→replace→restart→re-scan→revoke; no value disclosure; no history rewrite; rotate if real credential.
- **PM2 NOT APPLICABLE**; not claiming operational production injection; nothing live.

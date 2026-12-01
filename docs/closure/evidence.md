# Closure evidence (append-only)

## S0 — Status audit and remote setup (2026-12-01)

### S0a status audit

Working tree before stage work: `git status --short` → empty.
HEAD: `772d57b5e62f7be7ecc4c577ef8e87bfe56bb4ef`.
Single migration head: `backend/.venv/bin/alembic heads` → `a1b2c3d4e5f6 (head)` (exit 0).

| Item | Status | Evidence |
|---|---|---|
| python-jose → PyJWT | DONE | `pyproject.toml:33 pyjwt>=2.10,<3.0`; no `from jose`/`import jose` in app/tests; `tests/test_jwt_security.py:31 GOLDEN_JOSE_TOKEN`, `:93 alg_none`, `:100 rs256 algorithm_confusion`; commit `00ba09f` |
| audit allowlist empty | DONE | `security/audit-allowlist.yml:7 vulnerabilities: []`; pip-audit `No known vulnerabilities found`; checker `audit-allowlist: 0 finding(s), 0 allowlist entry(ies)` / `PASS` (exit 0) |
| undeclared deps | DONE | `pyproject.toml:23 psycopg[binary,pool]>=3.3,<4.0`, `:26 langgraph>=1.2,<2.0`, `:27 langgraph-checkpoint-postgres>=3.2,<4.0`; AST scan on frozen 3.11 tree: `runtime findings: 0`, `dev-only findings: 1` (`starlette`, pre-existing/open) |
| CI frozen import step | DONE | `.github/workflows/ci.yml:90-91` `uv run --frozen --no-sync python -c "import app.main; print('app.main import OK')"` |
| smoke-stack CI job | DONE | `.github/workflows/ci.yml:185 smoke`, `:198 docker compose -f backend/docker-compose.smoke.yml up --build -d` |
| MAX_TEST_SKIPS | DONE | `ci.yml:57 MAX_TEST_SKIPS: "11"` (clean-room observed 11); local fallback `conftest.py:31` = 89, CI overrides |
| migration role fix | DONE | `alembic/versions/a1b2c3d4e5f6_p10_dispatch_rls_grants.py:21 TEST_ROLE = "helix_runtime_test"` (granted conditionally); commit `b5489d3` |
| G12 live schema guard | DONE | `app/services/embeddings.py:296 assert_live_schema_matches`; `app/main.py:60` startup call; commits `64c07c4`, `5a4b662` |
| G13 placeholder guardrail | DONE | `app/core/config.py:40 PLACEHOLDER_MARKERS`, `:453-455 CREDENTIAL_FIELDS` scan; commit `527b56d` |
| preflight script | DONE | `scripts/preflight_db.sh` executable (3349 bytes), checks runtime role attributes + extensions; commit `82103f4` |
| G5 live/ready | DONE | `app/api/health.py` liveness/readiness/per-dependency probes; `tests/test_health_readiness.py` 11 tests PASSED; commits `af1cf44`, `df66f24`, `8ef0b17` |
| G6 guardrails | DONE | config enforces rate limit + fail_closed + circuit breaker + metrics token + OTEL waiver; `tests/test_production_config.py` G6 class PASSED; commits `6898b18`, `d53c809`, `772d57b` |

Clean-room targeted verification (Python 3.11.16, frozen env at `/tmp/opencode/helix-g5g6b`):
`pytest -q tests/test_jwt_security.py tests/test_health_readiness.py tests/test_production_config.py tests/test_production_template_boot.py` → `81 passed, 1 skipped`, exit 0.

### S0b pre-push checks — FINDINGS, push withheld

- `git remote add origin https://github.com/Hatemshalaby15071979/Helix-CX.git` → exit 0.
- `git ls-remote origin` → exit 0, output empty, `REF_COUNT=0` (remote empty, as supplied).
- `gh auth status` → logged in as `Hatemshalaby15071979`, token scopes `gist, read:org, repo, workflow` (token value not reproduced).
- `gitleaks detect --source . --log-opts='--all'` → exit 1, `54 commits scanned`, `leaks found: 9`. All nine are `generic-api-key`:
  1. `backend/tests/test_jwt_security.py:25` — `TEST_KEY = "golden-test-secret-key-0123456789abcdef"` (synthetic golden-test fixture).
  2. `backend/docker-compose.smoke.yml:26` — `SECRET_KEY: smoke-secret-key-...` (smoke test double).
  3. `backend/docker-compose.smoke.yml:27` — `THROTTLE_ACCOUNT_KEY_SECRET: smoke-throttle-...` (smoke test double).
  4. `backend/docker-compose.smoke.yml:28` — `TENANT_CONTEXT_HMAC_SECRET: 0123456789abcdef...` (smoke test double).
  5. `backend/docker-compose.smoke.yml:88` — same smoke HMAC value in the migration service.
  6. `docs/PHASE_4_2_6_FINAL_ACCEPTANCE_REPORT.md:49` — prose fragment `token, conversation/approval ...` (false positive).
  7. `backend/tests/agents/test_leakage_matrix.py:24` — `SYNTH_API_KEY_MARKER_7C1B` (synthetic canary).
  8. `backend/alembic/versions/f4d2a1e6b3c8_p4_hmac_tenant_context.py:30` — `DEV_SECRET_HEX = "c907..."` (64-hex dev-only constant).
  9. `backend/.env.example:9` — empty `THROTTLE_ACCOUNT_KEY_SECRET=` followed by another key (false positive).
  Assessment: no real customer credential or external-service token identified; all are synthetic/test-only or prose false positives. Rule 13 nonetheless says STOP on any finding — user decision requested before push.
- `.gitignore` covers `.env`, `.env.*` (except `.env.example`), venvs, `__pycache__`, `node_modules`, build output, keys/certs, dumps/backups. `git ls-files | grep '(^|/)\.env$'` → none tracked.
- `.gitignore` gap: `models/`, `audio/`, `recordings/`, `samples/` and `ops/voice-evidence/*.wav|mp3` are NOT ignored (`git check-ignore -v` → `NOT IGNORED`); six synthetic WAV/MP3 fixtures are already tracked.
- Tracked files >5 MB: none (`awk '$5 > 5242880'` → no rows).

No push, tag, or repository-settings change was performed. CI status: NOT VERIFIED (nothing pushed).

## S0b continuation — A2 STOP finding (2026-12-01)

Decision received: option 1 with remediation and verification before push. Work began on A2 first because it can invalidate the allowlist.

**F-NEW — migration dev-secret fallback can reach production (STOP).**
- Code path: `backend/alembic/versions/f4d2a1e6b3c8_p4_hmac_tenant_context.py:68`
  `_secret_hex()` returns `DEV_SECRET_HEX` when `TENANT_CONTEXT_HMAC_SECRET` is unset. Line 30 is the
  public dev constant; `:85-89` writes it into `app.tenant_auth_secret` (no grants to runtime roles);
  `:99-124` defines `app.current_tenant_id()` as SECURITY DEFINER using that stored secret to verify
  `app.tenant_token`, which is exactly the RLS tenant-isolation verifier.
- The application-side guardrail (`app/core/config.py:361-374`, G13 placeholder scan at `:453-455`)
  protects the *application process* only. Alembic is a separate process reading `os.environ`
  directly; `scripts/preflight_db.sh` checks role attributes and pgcrypto but NOT this env variable.
  `docker-compose.prod.yml` has no migration service that would inject the variable.
- Reproduction on a fresh PostgreSQL 16.16 database with `TENANT_CONTEXT_HMAC_SECRET` unset:
  `env -u TENANT_CONTEXT_HMAC_SECRET DATABASE_URL=postgresql+asyncpg://postgres:pg@localhost:55432/probe .venv/bin/alembic upgrade head`
  → `MIGRATE_EXIT=0`; query `SELECT encode(secret,'hex') FROM app.tenant_auth_secret WHERE id=1`
  → `c907171a9e308afcd314c7adddf9e8c50a4fdc2ccfe38cfe82886d6a787b23e4`, byte-for-byte the dev constant.
- Impact: the dev constant is public in the repo, so a party knowing it can mint a valid
  `app.tenant_token` for any tenant id and pass the RLS verifier. The fallback is not safe for production.
- Rule 9 forbids editing the applied revision. Therefore A2's requested allowlist was NOT applied and
  the push was NOT performed. STOP and ask for a remediation decision.

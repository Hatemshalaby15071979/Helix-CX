# Helix-CX Phase 4.2 — Production Rollout Runbook (operator)

This runbook covers **operator actions only**. No deployment is performed by the
application codebase or by the agent that produced this document. Phase 4.2 code
acceptance is separate from production deployment approval.

## 0. Preconditions
- A maintenance window is scheduled; rollback path is reviewed.
- A staging environment mirrors production (PostgreSQL + Redis + Ollama).
- Backups of the production database are verified restorable.
- The application version under test contains migrations:
  - `217a8c4f0e1c` (baseline RLS),
  - `f4d2a1e6b3c8` (HMAC tenant context),
  - `a9b7c3d1e4f2` (approval conversation binding).

## 1. Database role provisioning
Create/verify three distinct identities:

| Role | Purpose | Attributes |
|---|---|---|
| `helix_migrator` | Alembic upgrades, RLS policy creation, verifier ownership | Owns schema objects, LOGIN, may be superuser **only** in the migration window |
| `helix_runtime` | Normal application + tool/approval sessions | `NOLOGIN`, `NOSUPERUSER`, `NOBYPASSRLS`, DML-only, no table ownership |
| `helix_checkpoint` (optional) | LangGraph checkpointer pool | `NOSUPERUSER`, `NOBYPASSRLS`, DML on `checkpoints*`, no business-table access |

Rules:
- Runtime/checkpoint roles must **not** be members of `helix_migrator` or any role with `BYPASSRLS`/`SUPERUSER`.
- Runtime roles must not own `checkpoints`, `checkpoint_writes`, `checkpoint_blobs`, or business tables.
- Application connects as a login role that may `SET ROLE helix_runtime`; the login role must not inherit privileged roles.
- Verify: `SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname IN (...)`.

**R13-G — enforced at startup.** The application refuses to start when
`ENVIRONMENT=production` and `current_user` is a superuser or has `BYPASSRLS`
(`app/db/runtime_role.py`; the query is
`SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user`).
The check uses `current_user`, so it holds whether the app logs in directly as
`helix_runtime` or through a login role that `SET ROLE`s into it. Migrations
run with the `helix_migrator` (owner) credential, never with `helix_runtime`;
the runtime role cannot perform DDL. The smoke stack in
`backend/docker-compose.smoke.yml` uses the same split: `api` connects as
`helix_runtime`, `migrate` runs as the owner (`postgres`).

## 2. HMAC secret generation and storage
1. Generate 32 random bytes: `openssl rand -hex 32`.
2. Store the hex value in the secret manager (Vault/K8s Secret) as `TENANT_CONTEXT_HMAC_SECRET`.
3. Inject the **same** value into:
   - the application environment, and
   - the migration environment when running `f4d2a1e6b3c8` (the migration writes it into `app.tenant_auth_secret`).
4. Never place the secret in source control, logs, or Docker image layers.
5. The runtime role must have **no** privilege on `app.tenant_auth_secret`.

## 3. Secret rotation
1. Generate a new secret; add it as a second row/version in `app.tenant_auth_secret` if the verifier is extended, **or** schedule a brief maintenance window for atomic replacement.
2. Update the application secret and the DB row in the same window; restart all app instances (verifier reads the row per call).
3. Verify with startup validation (section 8). A mismatch fails closed (all tenant queries return no rows), which is the intended safe failure.

## 4. Alembic migration order
Run with the **migration** credential, not the runtime credential.

Before upgrading, run the preflight check (connectivity, `helix_runtime` and its
safety attributes, pgvector/pgcrypto availability). It exits non-zero with a
readable error instead of letting a migration fail halfway:

```
DATABASE_URL=postgresql+asyncpg://<migrator>@<host>/<db> scripts/preflight_db.sh
```

Then apply the migrations:

```
DATABASE_URL=postgresql+asyncpg://<migrator>@<host>/<db> alembic upgrade head
```

Order: `801251...` → `bd9d...` → `4a149...` → `dbc187...` → `7c596...` → `e612...` → `217a8...` → `f4d2a...` → `a9b7...`.

- `f4d2a1e6b3c8` creates `pgcrypto`, `app.tenant_auth_secret`, the SECURITY DEFINER verifier, rewrites business and checkpoint policies, and creates checkpoint tables if absent (compatible with `AsyncPostgresSaver.setup()`).
- `a9b7c3d1e4f2` adds nullable approval binding columns and a tenant-aware composite FK `(tenant_id, conversation_id)` → `conversations(tenant_id, id)`. Existing approvals remain valid (NULL binding).

## 5. RLS validation (as the runtime role)
```
SELECT tablename, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relrowsecurity;
SELECT count(*) FROM pg_policies WHERE tablename IN ('checkpoints','checkpoint_writes','checkpoint_blobs');
```
Expect RLS + FORCE on all tenant tables and three checkpoint policies using `app.current_tenant_id()`.

## 6. Runtime credential provisioning
- Configure the application DSN with the runtime login (not the migrator).
- Set `ENVIRONMENT=production`, `DEBUG=false`, `SECRET_KEY`, `THROTTLE_ACCOUNT_KEY_SECRET` (>=32 chars), and `TENANT_CONTEXT_HMAC_SECRET`.
- Configure checkpoint DSN with the checkpoint role (or the same runtime role if the separate role is not used).

## 7. Checkpointer initialization
- The application lifespan opens the `AsyncConnectionPool` and calls `checkpointer.setup()` **once** at startup. No per-request setup. Do not run setup with the migrator credential at runtime.

## 8. Application startup verification
Production startup fails closed unless all pass:
- main DB role: `rolsuper=false`, `rolbypassrls=false` (enforced by `app/db/runtime_role.py`, R13-G);
- checkpoint role: same strict check (`strict_runtime_role=True`);
- HMAC validator (9 checks): verifier exists, is SECURITY DEFINER, owner is admin, locked search_path, secret table exists, secret not readable by runtime, app-minted token accepted, forged token rejected, tenant/token mismatch rejected.

Smoke test: start one instance, confirm `/api/v1/health` is healthy, then run a single authenticated agent run and approval flow in staging.

## 9. Rollback strategy
1. `alembic downgrade f4d2a1e6b3c8` (removes approval binding) then `alembic downgrade 217a8c4f0e1c` (removes HMAC verifier and restores raw-GUC policies). **Rollback restores the spoofable legacy design** — treat as an emergency-only step.
2. Revert application version.
3. Rotate the HMAC secret after rollback to invalidate any tokens minted by the rolled-back version.

## 10. Recovery after failed migration
- Alembic migrations are transactional on PostgreSQL; a failed step rolls back. Inspect `alembic_version` before retrying.
- If `f4d2a1e6b3c8` partially applies (e.g., extension created but function failed), resolve the specific DDL error and re-run; all statements are idempotent (`IF NOT EXISTS`, `CREATE OR REPLACE`, `ON CONFLICT`).
- Do not point the runtime role at a half-migrated schema — keep the application stopped until `alembic current` reports the expected head.

## 11. Post-deployment security checks
- Confirm runtime cannot read `app.tenant_auth_secret` (`SELECT` must fail with permission denied).
- Confirm runtime cannot replace `app.current_tenant_id()`.
- Confirm cross-tenant checkpoint SELECT returns 0 rows with a forged token.
- Confirm approval binding: an approval for conversation A cannot resume conversation B.
- Review structured logs for redaction of tokens/secrets.

## Explicit non-claim
This runbook documents operator responsibilities. It does **not** assert that production credentials have been provisioned or that any deployment has occurred. That evidence must come from the operator's change record.

---

## 12. Deployment-readiness checklist (P4.2.9)

These three categories are **distinct**. Repository tests never satisfy the
second or third category.

### 12.1 Repository implementation complete — evidenced by automated tests
- [x] LangGraph orchestration, HMAC tenant identity, RLS, approval binding (Phases 4.2.1–4.2.8).
- [x] Durable resume dispatch outbox + state machine (`c1d2e3f4a5b6`).
- [x] Atomic approval + dispatch commit in the HTTP resume endpoint.
- [x] Background dispatcher in FastAPI lifespan (claim / retry / lease recovery).
- [x] Live PostgreSQL checkpointer HTTP happy-path test.
- [x] Full PostgreSQL, SQLite and Redis regression suites passing on isolated environments.
- [x] Startup privilege + HMAC preflight implemented.

### 12.2 Operator provisioning complete — operator evidence required
- [ ] Production runtime roles created (`NOSUPERUSER`, `NOBYPASSRLS`, no privileged membership).
- [ ] Migration credential separated from runtime; not used for API execution.
- [ ] Checkpoint runtime credential configured (or documented reuse of runtime role).
- [ ] HMAC secret generated in a secret manager and injected to app + migration.
- [ ] Database grants applied; `app.tenant_auth_secret` unreadable by runtime.
- [ ] RLS + FORCE RLS verified against **actual production roles**.
- [ ] SECURITY DEFINER verifier ownership/search_path verified.
- [ ] Startup preflight confirmed on a staged instance.

### 12.3 Production deployment complete — operator evidence required
- [ ] Approved `alembic upgrade head` executed in a maintenance window.
- [ ] Application version deployed with `ENVIRONMENT=production` and required secrets.
- [ ] Runtime checks passed at startup (role + HMAC validator).
- [ ] End-to-end authenticated workflow verified in production.
- [ ] Monitoring/alerting active for dispatch retries, FAILED events and lease recovery.
- [ ] Rollback procedure verified (including HMAC secret rotation after rollback).

**No production deployment is authorized by this repository work.** Categories
12.2 and 12.3 remain open until the operator records evidence.

---

## 13. Operational acceptance status (P4.5.8 update)

| Category | Status | Evidence |
|---|---|---|
| Codebase — agent orchestration + multi-agent execution | COMPLETE | Phase 4.2–4.4 acceptance reports; automated suites passing on isolated PG/SQLite |
| Codebase — security + regression | COMPLETE | HMAC/RLS matrices, adversarial 19/19 blocked, full suites passing |
| Operator — production runtime roles (NOSUPERUSER/NOBYPASSRLS) | PENDING | No operator provisioning evidence exists |
| Operator — migration credential separation | PENDING | No operator evidence |
| Operator — HMAC secret provisioned in secret manager | PENDING | No operator evidence |
| Operator — DB grants + production RLS verification | PENDING | Verified only in isolated disposable DBs |
| Operator — checkpointer credential configured | PENDING | No operator evidence |
| Deployment — approved production migration | PENDING | Not executed |
| Deployment — application deployed | PENDING | Not deployed |
| Deployment — monitoring/alerting active | PENDING | Definitions provided (`backend/ops/monitoring/`), not deployed |
| Deployment — live authenticated workflow in production | PENDING | Verified only in isolated test environments |
| Deployment — rollback verified | PENDING | Procedure documented, not executed |

No production credentials were generated or exposed during Phase 4.5.

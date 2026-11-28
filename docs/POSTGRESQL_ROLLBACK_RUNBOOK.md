# PostgreSQL Rollback Runbook — Phase 3D.1A

Rollback for Alembic migration `217a8c4f0e1c` (RLS tenant isolation) →
`e612000dd64e`. **Operate only on a positively-identified disposable or
backed-up database. Never run downgrade against production.** Companion:
`docs/RLS_ROLLBACK.md`.

---

## 0. Target environment facts

- PostgreSQL **16.16** + pgvector **0.8.7** (verified).
- Async driver: `postgresql+asyncpg://…`. `DATABASE_URL` is read by
  `backend/app/core/config.py` (pydantic-settings); `alembic` reads the same
  `settings.DATABASE_URL` (`backend/alembic/env.py`). Real environment
  variables override any `.env` value.
- Migrations live in `backend/alembic/versions/`; run `alembic` from
  `backend/`.
- Head: `217a8c4f0e1c`. Rollback target: `e612000dd64e`. (No `eaeb41eeb10c`
  merge, no `53a2ee537a5e` RLS revision in this repository.)

---

## 1. Database backup requirements (MANDATORY before downgrade)

Before any `alembic downgrade`:

- [ ] Take a **full logical backup** AND verify it restores:
      `pg_dump --format=custom --file=pre_downgrade.dump "$DATABASE_URL"` (or a
      provider snapshot / PITR restore point). Test-restore into a scratch DB.
- [ ] OR operate on a **fresh disposable database** (the Phase 3D.1A approach:
      a throwaway container/volume, loopback-only, dedicated test credentials,
      separate from any shared/production instance).
- [ ] Record baseline evidence **before** downgrade:
  - row counts for all 10 tenant tables + shared tables;
  - representative record identifiers (e.g. `SELECT id, tenant_id ... LIMIT n`);
  - total `public` table count; `pg_extension` (`vector`); `pg_policies`;
    `alembic_version`.
- [ ] Save backup artifact **outside** the repository; never commit dumps
  (`.gitignore` ignores `*.dump`, `*.sql.gz`, `backups/`, `*.db`, …).
- [ ] **Never commit database passwords or a populated `.env`.**

---

## 2. Pre-flight identity checks (no credentials printed)

Run as a privileged-but-not-production operator; do **not** echo `$DATABASE_URL`
or `pg_dump` output, do **not** `docker inspect` raw env. Confirm disposable /
not production **positively** before downgrade:

```sql
SELECT current_database();            -- expected disposable name
SELECT current_user;                  -- expected disposable role
SHOW server_version;                  -- 16.16 ...
SELECT extversion FROM pg_extension WHERE extname='vector';   -- 0.8.7
SELECT version_num FROM alembic_version;                       -- current revision
SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
  WHERE c.relkind='r' AND n.nspname='public';                  -- table count
```

Host check **without printing credentials**: inspect connection string scheme
+ hostname only (strip userinfo), e.g. `psql --no-password`, or
`python -c` urlparse printing `scheme://host:port/dbname`. Confirm host is
loopback/local disposable or a clearly-named non-production instance; confirm
it is **not** the production endpoint and not a shared `arabic-ecc-db` /
`helix-pg` / n8n database. **If the target cannot be positively identified as
disposable → STOP. Do not downgrade.**

### `helix_runtime` role pre-check

```sql
SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb,
       rolcanlogin, rolreplication, rolbypassrls
FROM pg_roles WHERE rolname='helix_runtime';
-- expect rolsuper=f rolcanlogin=f rolbypassrls=f rolcreatedb=f rolcreaterole=f rolreplication=f
SELECT * FROM pg_auth_members
WHERE member = (SELECT oid FROM pg_roles WHERE rolname='helix_runtime')
   OR roleid = (SELECT oid FROM pg_roles WHERE rolname='helix_runtime');   -- expect 0 rows
```

---

## 3. Current revision verification

```bash
cd backend
alembic current            # expect 217a8c4f0e1c (head) before rollback
alembic heads              # expect single head 217a8c4f0e1c
alembic history            # full chain; confirm e612000dd64e -> 217a8c4f0e1c
```
`alembic current` output must match `alembic_version.version_num`.

---

## 4. Downgrade-path inspection

```bash
alembic downgrade e612000dd64e --sql   # offline: emit SQL, review, do not apply blindly
```
Confirm the only step is `217a8c4f0e1c -> e612000dd64e`. No intermediate
migration exists; no unrelated schema/data change is reverted. Confirm expected
operations match `docs/RLS_ROLLBACK.md` §3 (`DROP POLICY`, `NO FORCE`,
`DISABLE`, revokes, `DROP FUNCTION`, `DROP SCHEMA app`, `DROP ROLE`).

---

## 5. Upgrade commands

```bash
cd backend
export DATABASE_URL=...        # disposable target; never print this value
alembic upgrade head
alembic current                # -> 217a8c4f0e1c (head)
alembic heads                  # -> 217a8c4f0e1c (head)
```

---

## 6. Downgrade commands

```bash
cd backend
# preflight §1 + §2 + §3 + backup verified; disposable confirmed
alembic downgrade e612000dd64e
alembic current                # -> e612000dd64e
```
Do **not** use `alembic stamp`, `alembic downgrade base`, manual `psql` DDL,
alternate drivers, or scripts to emulate the migration. If you lack permission
to run `alembic downgrade`, **stop and record the blocker** — never bypass it.

---

## 7. Post-downgrade validation queries

```sql
-- revision
SELECT version_num FROM alembic_version;            -- expect e612000dd64e

-- 10 tables still exist + RLS fully off (pg_class, NOT pg_tables)
WITH t(tname) AS (VALUES
 ('users'),('customers'),('conversations'),('documents'),('document_chunks'),
 ('approvals'),('audit_events'),('interactions'),('support_cases'),('refresh_tokens'))
SELECT count(*) FILTER (WHERE c.oid IS NOT NULL)      AS tables_found,          -- 10
       count(*) FILTER (WHERE c.relrowsecurity)       AS rls_enabled,           -- 0
       count(*) FILTER (WHERE c.relforcerowsecurity)  AS force_rls,             -- 0
       count(*)                                       AS total_checked          -- 10
FROM t LEFT JOIN pg_class c ON c.relname=t.tname AND c.relkind='r'
  AND c.relnamespace=(SELECT oid FROM pg_namespace WHERE nspname='public');

-- policies introduced by the migration are gone
SELECT count(*) FROM pg_policies WHERE schemaname='public' AND policyname='tenant_isolation';  -- 0

-- artifacts removed
SELECT count(*) FROM pg_proc WHERE proname='current_tenant_id';                 -- 0
SELECT count(*) FROM pg_namespace WHERE nspname='app';                          -- 0
SELECT count(*) FROM pg_roles WHERE rolname='helix_runtime';                    -- 0 (role dropped)

-- pgvector intact; no unrelated tables dropped
SELECT extversion FROM pg_extension WHERE extname='vector';                     -- 0.8.7
```
Plus **data preservation**: re-run baseline row counts + `SELECT id …` checks
from §1; all counts + identifiers unchanged. `DROP POLICY` is not equivalent
to `DISABLE ROW LEVEL SECURITY`; require BOTH `relrowsecurity=f` AND
`relforcerowsecurity=f` (the corrective `NO FORCE` step guarantees this).

---

## 8. Restoration commands

```bash
cd backend
alembic upgrade head
alembic current                # -> 217a8c4f0e1c (head)
```
Then verify (disposable DB): `relrowsecurity=t` + `relforcerowsecurity=t` on
all 10; 10 `tenant_isolation` policies
(`FOR ALL USING (tenant_id=app.current_tenant_id()) WITH CHECK (tenant_id=app.current_tenant_id())`);
`helix_runtime` recreated `NOLOGIN NOSUPERUSER NOBYPASSRLS NOREPLICATION`;
`app.current_tenant_id()` + `app` schema restored; data intact; `alembic
heads` single `217a8c4f0e1c`. Leave the disposable DB **fully upgraded**.
Re-run `pytest backend/tests/test_rls_integration.py` against it as
`helix_runtime`. Cross-tenant checks (restricted role): **SELECT / INSERT /
UPDATE / DELETE** isolation, **missing tenant context**, **pooled-connection
isolation** — see `docs/RLS_ROLLBACK.md` §5.

---

## 9. Security implications

- **RLS disabled while at `e612000dd64e`**: tenant isolation at the storage
  engine is OFF. The only barrier is application-level `tenant_id` filtering.
  Treat any exposure during the rolled-back window as elevated risk; keep it
  brief; do not serve production traffic at this revision.
- **`helix_runtime`** during `e612000dd64e` does not exist; app must connect
  as another role. After restoration it is `NOLOGIN NOSUPERUSER NOBYPASSRLS
  NOREPLICATION`, no memberships, DML on 10 tenant tables + `SELECT` shared;
  `app.current_tenant_id()` returns `NULL` without `app.tenant_id` → no rows.
- **Transaction-local context** (`set_config(..., is_local=true)`) prevents
  cross-request leakage on pooled connections; `reset_tenant_context` is
  defensive. Never set `app.tenant_id` from client input; it comes from the
  authenticated principal.
- **FORCE ROW LEVEL SECURITY** prevents table-owner bypass; owner/superuser
  roles other than `helix_runtime` are not used by the app.
- **Corrective migration note**: a minimal patch to `217a8c4f0e1c.downgrade()`
  adds `NO FORCE` + `REVOKE USAGE ON SCHEMA public` (see
  `docs/RLS_ROLLBACK.md` §4). It does not alter `upgrade()`, revision ids, or
  applied state. **Review before applying in any shared/production
  environment.** No claim is made that any production DB has this applied.
- **Secrets**: never commit `.env`, dumps, keys; `.gitignore` covers `.env`,
  `.env.*`, `!.env.example`, `*.dump`, `*.key`, `*.pem`, `secrets/`, ….

---

## 10. Recovery procedures

**A. Downgrade command failed / partial?** Alembic uses **transactional DDL**;
a failed migration **rolls back** — `alembic current` will still show
`217a8c4f0e1c`. Re-run preflight; read the exact error (e.g. the original
`role "helix_runtime" cannot be dropped because some objects depend on it`
/ `privileges for schema public`, fixed by corrective `REVOKE USAGE ON SCHEMA
public`; `relforcerowsecurity` left on, fixed by `NO FORCE`). Re-run
`alembic downgrade e612000dd64e`. Never hand-patch with `psql` and `stamp`.

**B. Wrong revision.** `alembic current`. To return to head:
`alembic upgrade head`. To redo rollback: `alembic upgrade head` then
`alembic downgrade e612000dd64e`. Do **not** `stamp`.

**C. Data restore.** From the verified backup taken in §1: create a fresh
disposable DB, `pg_restore`, `alembic upgrade head`, re-verify §7. Never
restore over production without change control.

**D. Post-downgrade check fails** (RLS still on / policy remains / role
remains / FORCE still set / data mismatch): **STOP.** Do not `stamp`. Restore
from backup (C), or `alembic upgrade head` to re-enable RLS, then re-review
the corrective strategy in `docs/RLS_ROLLBACK.md` §4 before retrying on
disposable infra.

**E. RLS-exposure worry at `e612000dd64e`.** `alembic upgrade head`
immediately to restore `217a8c4f0e1c`; verify §8; review access.

**F. `helix_runtime` cannot log in.** It is `NOLOGIN` by design; app connects
as another role + `SET ROLE helix_runtime`, or `GRANT helix_runtime TO
<app_login>`. Membership does not grant `rolbypassrls`.

---

## 11. Safe vs unsafe summary

| Action | Safe? |
|--------|-------|
| `alembic upgrade head` on disposable/backed-up DB | SAFE |
| `alembic downgrade e612000dd64e` on **disposable**, verified, backed-up DB after preflight | SAFE (with corrective patch) |
| `alembic downgrade …` on production | **NOT SAFE — refuse** |
| `alembic downgrade base` / `DROP TABLE` / manual `psql` DDL to emulate migration | **NOT SAFE / not permitted** |
| `alembic stamp` to fake revision | **NOT SAFE** |
| `alembic downgrade` without backup + disposable confirmation | **NOT SAFE** |
| `alembic downgrade` if permission denied | **STOP + record blocker** |
| Commit `.env` / dumps / keys / real `DATABASE_URL` | **NOT SAFE** |

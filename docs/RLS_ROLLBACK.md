# RLS Rollback — Phase 3D.1A

Row-Level Security (RLS) tenant isolation in this project is introduced and
removed by a **single** Alembic migration. This document records the *actual*
behavior of that migration, including a corrective fix discovered during
Phase 3D.1A verification on a disposable PostgreSQL 16.16 database.

All verification below was performed against a **disposable** PostgreSQL 16.16 +
pgvector 0.8.7 container (`phase3d1a-pg`, loopback port `5544`, database
`phase3d1a_migration`, role `helix_test`). **No production database was used.**
No credentials are recorded here.

---

## 1. Migration identity (actual repository state)

| Fact | Actual value |
|------|--------------|
| RLS migration file | `backend/alembic/versions/217a8c4f0e1c_p3c_postgres_rls_tenant_isolation.py` |
| `revision` | `217a8c4f0e1c` |
| `down_revision` | `e612000dd64e` |
| Pre-RLS rollback target | `e612000dd64e` (`e612000dd64e_p4_b4_approval_bound_execution.py`) |
| Current migration head | `217a8c4f0e1c` (single head; `alembic heads` → `217a8c4f0e1c (head)`) |
| Total migrations in chain | 7 (`801251257afd` → `bd9d409a79f2` → `4a149c34597c` → `dbc187cb14cf` → `7c596bf3621a` → `e612000dd64e` → `217a8c4f0e1c`) |

> **Reported identifiers that do NOT match this repository.** The task brief
> referenced an RLS migration `53a2ee537a5e` and a merge migration head
> `eaeb41eeb10c`. **Neither exists** in `backend/alembic/versions/`. The actual
> RLS revision is `217a8c4f0e1c`, the actual head is `217a8c4f0e1c`, and there
> is no merge migration. `alembic current` after `alembic upgrade head` prints
> `217a8c4f0e1c (head)`, never `eaeb41eeb10c`. The pre-RLS target
> `e612000dd64e` **is** correct. Similarly, no `ecosystem.config.cjs` PM2 files
> exist (see `POSTGRESQL_ROLLBACK_RUNBOOK.md` and Phase 3D.1A ledger).

---

## 2. What `upgrade()` does (PostgreSQL only; no-op on SQLite)

`upgrade()` returns immediately on non-PostgreSQL dialects. On PostgreSQL it:

1. `CREATE ROLE helix_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS NOREPLICATION`
   (only if the role does not already exist; `DO $$ ... $$`).
2. `GRANT USAGE ON SCHEMA public TO helix_runtime`.
3. `CREATE SCHEMA IF NOT EXISTS app` + `GRANT USAGE ON SCHEMA app TO helix_runtime`.
4. `CREATE OR REPLACE FUNCTION app.current_tenant_id() RETURNS uuid LANGUAGE sql STABLE`
   returning `NULLIF(current_setting('app.tenant_id', true), '')::uuid`;
   `GRANT EXECUTE ... TO helix_runtime`.
5. For each of the **10** tenant-owned tables:
   - `ALTER TABLE <t> ENABLE ROW LEVEL SECURITY;`
   - `ALTER TABLE <t> FORCE ROW LEVEL SECURITY;`
   - `DROP POLICY IF EXISTS tenant_isolation ON <t>;`
   - `CREATE POLICY tenant_isolation ON <t> FOR ALL USING (tenant_id = app.current_tenant_id()) WITH CHECK (tenant_id = app.current_tenant_id());`
   - `GRANT SELECT, INSERT, UPDATE, DELETE ON <t> TO helix_runtime;`
6. `GRANT SELECT` on shared tables (`tenants`, `embedding_models`, `roles`,
   `permissions`, `user_roles`, `messages`) to `helix_runtime`.
7. `GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO helix_runtime`.

### The ten tenant-owned tables

`users`, `customers`, `conversations`, `documents`, `document_chunks`,
`approvals`, `audit_events`, `interactions`, `support_cases`, `refresh_tokens`.

(Exactly these names; verified against `pg_class`.) Shared tables are **not**
RLS-protected: `tenants`, `embedding_models`, `roles`, `permissions`,
`user_roles`, `messages`.

### Tenant context mechanism

- GUC name: `app.tenant_id`.
- `app.db.tenant_context.set_tenant_context(session, tenant_id)` →
  `SELECT set_config('app.tenant_id', :tid, true)` — `is_local=true`
  (**transaction-local**; auto-clears on COMMIT/ROLLBACK; safe for pooled
  connections because every transaction re-sets it).
- `reset_tenant_context(session)` → `set_config('app.tenant_id', NULL, true)`.
- `app.current_tenant_id()` returns `NULL` when the GUC is unset/empty; a `NULL`
  tenant makes `tenant_id = app.current_tenant_id()` non-true → **no rows are
  visible and no writes are allowed** for `helix_runtime`.
- `get_current_principal()` (`app/core/deps.py`) derives `tenant_id` from the
  **authenticated principal**, never from client input.

### Runtime role privileges (verified)

`helix_runtime`: `rolsuper=false`, `rolcanlogin=false`, `rolbypassrls=false`,
`rolcreatedb=false`, `rolcreaterole=false`, `rolreplication=false`,
`rolinherit=true`. **No role memberships** in either direction
(`pg_auth_members` empty for it). It receives table DML on the 10 tenant tables
+ `SELECT` on shared tables; **nothing indirectly grants RLS bypass**. The app
connects as a separate login and `SET ROLE helix_runtime`, or a dedicated login
member `GRANT helix_runtime TO <app_login>` (membership does **not** confer
`rolbypassrls`). `helix_runtime` is `NOLOGIN` by design in this migration.

---

## 3. What `downgrade()` does — **actual** behavior (with corrective fix)

`downgrade()` returns immediately on non-PostgreSQL dialects. On PostgreSQL it
reverts revision `217a8c4f0e1c` → `e612000dd64e`. **Only this one migration is
reverted** — there are no intermediate migrations between `e612000dd64e` and
`217a8c4f0e1c`, and **no unrelated schema or data changes** are undone. The
downgrade does **not** drop any application table or delete application data;
only RLS artifacts created by `upgrade()` are removed.

Per table it now performs, in order:

1. `DROP POLICY IF EXISTS tenant_isolation ON <t>;`
2. `ALTER TABLE <t> NO FORCE ROW LEVEL SECURITY;`   ← **added (corrective)**
3. `ALTER TABLE <t> DISABLE ROW LEVEL SECURITY;`

Then:

4. `REVOKE SELECT, INSERT, UPDATE, DELETE ON <t> FROM helix_runtime;` (10 tables)
5. `REVOKE SELECT` on shared tables `FROM helix_runtime;`
6. `REVOKE USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public FROM helix_runtime;`
7. `REVOKE USAGE ON SCHEMA public FROM helix_runtime;`   ← **added (corrective)**
8. `DROP FUNCTION IF EXISTS app.current_tenant_id();`
9. `DROP SCHEMA IF EXISTS app;`
10. `DROP ROLE IF EXISTS helix_runtime;`

---

## 4. Discrepancy discovered in Phase 3D.1A and corrective strategy

**Stopped the sequence** per policy. Recorded evidence below.

### 4a. Original `downgrade()` could not reach the pre-RLS state — `DROP ROLE` failed

First real `alembic downgrade e612000dd64e` run on the disposable DB (after
`alembic upgrade head` + verifying 10/10 RLS+FORCE + 10 policies):

```
Running downgrade 217a8c4f0e1c -> e612000dd64e, Phase 3C: ...
asyncpg.exceptions.DependentObjectsStillExistError:
    role "helix_runtime" cannot be dropped because some objects depend on it
DETAIL:  privileges for schema public
[SQL: DROP ROLE IF EXISTS helix_runtime;]
```

Alembic uses **transactional DDL**; the migration transaction **rolled back
fully**. `alembic current` remained `217a8c4f0e1c`. RLS was untouched. Exit
code was non-zero. **`alembic downgrade e612000dd64e` did NOT succeed.**

Root cause: `upgrade()` grants `USAGE ON SCHEMA public` to `helix_runtime`,
but original `downgrade()` never `REVOKE`s schema-level privileges on `public`.
The `REVOKE`s in the original only covered tables/sequences, then
`DROP SCHEMA app`, then `DROP ROLE` — leaving `privileges for schema public`
dependent on the role.

### 4b. `DISABLE ROW LEVEL SECURITY` alone does NOT clear FORCE

PostgreSQL `relrowsecurity` and `relforcerowsecurity` are **separate** flags.
Original `downgrade()` only ran `ALTER TABLE <t> DISABLE ROW LEVEL SECURITY;`.
Empirically on a scratch table:

```
after DISABLE only : relrowsecurity=f relforcerowsecurity=t
after NO FORCE     : relrowsecurity=f relforcerowsecurity=f
```

Original `downgrade()` would have left `forcerowsecurity=true` on all ten
tables even after policies were dropped. The pre-RLS state
(`rowsecurity=false`, `forcerowsecurity=false`) **requires
`ALTER TABLE <t> NO FORCE ROW LEVEL SECURITY;`**. **Dropping a policy is not
equivalent to disabling RLS.**

### Safest corrective migration strategy (chosen)

- **Stop; inspect; not casual.** The migration `217a8c4f0e1c` is committed at
  HEAD `4303bff` (commit `feat(phase-3c): PostgreSQL RLS tenant isolation +
  26 tests`) and Phase 3D.1 ledger entry **009** records it applied on shared
  disposable infrastructure (`helix-pg`, port 5433). *(R14-C note: that shared
  5433 instance is tainted as evidence — grants added by hand, tenant-auth
  secret altered; see `AGENTS.md` §1. This line records where a migration was
  applied historically and makes no PASS claim.)* We therefore **did NOT**
  renumber, rename, re-base, or re-issue the revision, and we **did NOT touch
  `upgrade()`** or any previously applied schema effect.
- Alembic does **not checksum** migration bodies. Already-applied databases
  are stamped `217a8c4f0e1c`; they are unaffected. The correction changes only
  what happens on a **subsequent `downgrade()`**.
- **Minimal patch, `downgrade()` only:** add `ALTER TABLE ... NO FORCE ROW
  LEVEL SECURITY` before `DISABLE`, and `REVOKE USAGE ON SCHEMA public FROM
  helix_runtime` before `DROP ROLE`. Nothing else changed.
- Re-ran the **full** sequence on a clean disposable DB (no reliance on the
  rolled-back attempt): `alembic upgrade head` → verify →
  `alembic downgrade e612000dd64e` → verify → `alembic upgrade head` → verify.

**Production note:** for any environment where `217a8c4f0e1c` is already
applied, review this patch before downgrading; it is safe because it only adds
`NO FORCE` + `REVOKE USAGE ON SCHEMA public`. Real deployed shared databases
must additionally satisfy the runbook preflight + backup requirements. We do
not claim this corrective migration has been applied to any production or
shared database.

---

## 5. Verified end state (empirical, disposable DB)

| Stage | RLS enabled (10) | FORCE RLS (10) | `tenant_isolation` policies | Alembic revision |
|-------|:----------------:|:--------------:|:---------------------------:|------------------|
| Before downgrade (after upgrade) | 10 | 10 | 10 | `217a8c4f0e1c` |
| After downgrade | 0 | 0 | 0 | `e612000dd64e` |
| After restoration (`upgrade head`) | 10 | 10 | 10 | `217a8c4f0e1c` |

- All 10 tables **still exist** after downgrade; 18 public tables intact;
  pgvector `0.8.7` intact; no unrelated object removed.
- **Policy-removal count: 10 → 0** (10 `tenant_isolation` policies removed;
  0 remain; `pg_policies` empty in `public`).
- `app.current_tenant_id()` dropped; `app` schema dropped; `helix_runtime`
  role dropped on downgrade; recreated on restoration.
- `app.tenant_id` GUC never persisted (transaction-local).

### Data preservation (disposable DB, seeded rows)

| Check | Before downgrade | After downgrade | After restoration |
|-------|------------------|-----------------|-------------------|
| `tenants` count | 1 | 1 | 1 |
| `customers` count | 1 | 1 | 1 |
| seeded `customers.id` | `22222222-…2222` | `22222222-…2222` | `22222222-…2222` |
| seeded `tenants.id` | `11111111-…1111` | `11111111-…1111` | `11111111-…1111` |
| all other tables | 0 | 0 | 0 |

### Cross-tenant isolation (restricted role `helix_runtime`, empirical)

`SET ROLE helix_runtime`, two tenants `aaaaaaaa-…` / `bbbbbbbb-…`:

- **SELECT**: with `app.tenant_id`=A, `count(*) FROM customers`=1; rows with
  `tenant_id`=B are invisible (`0`); explicit `WHERE tenant_id=B` still `0`.
- **INSERT**: inserting a row with `tenant_id`=B while context=A →
  `ERROR: new row violates row-level security policy for table "customers"`.
- **UPDATE**: `UPDATE customers SET name=... WHERE id=<B row>` → `UPDATE 0`;
  B's data unchanged (`hacked_rows=0`).
- **DELETE**: `DELETE FROM customers WHERE id=<B row>` → `DELETE 0`; B intact.
- **Missing tenant context**: `RESET app.tenant_id` → `count(*)=0`; INSERT →
  RLS violation; `app.current_tenant_id()` returns `NULL`.
- **Pooled connection**: same session, `set_config(...,A)`→count 1,
  `set_config(...,B)`→count 1, `RESET`→count 0; `is_local=true` means nothing
  leaks across transactions. `test_rls_integration.py` (17 tests) passes.
- `SELECT count(*)` on `tenants` (shared) works without tenant context.

---

## 6. Rollback commands (disposable DB only)

See `POSTGRESQL_ROLLBACK_RUNBOOK.md`. Short form:

```bash
cd backend
export DATABASE_URL=...   # disposable target; NEVER production
alembic current
alembic upgrade head
alembic downgrade e612000dd64e
alembic current           # -> e612000dd64e
# validate (pg_class / pg_policies) ...
alembic upgrade head
alembic current           # -> 217a8c4f0e1c (head)
```

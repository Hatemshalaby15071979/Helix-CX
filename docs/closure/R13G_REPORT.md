# R13-G — runtime-role coverage in CI, destructive-fixture guard, production-role answer

- **Stage:** R13-G
- **Agent:** B (OpenCode)
- **Branch:** `agent/B/r13g` — PR https://github.com/Hatemshalaby15071979/Helix-CX/pull/10
- **Started:** 2026-12-07T21:36Z
- **Head commit:** `b4e8677`
- **CI on the head commit:** run `47926497880` — **success**, all three jobs green.

---

## 0. The answer, at the top

**Yes — in the production compose template the runtime path can connect as a
superuser or a `BYPASSRLS` role.** `backend/docker-compose.prod.yml` takes the
whole DSN from the operator as `${DATABASE_URL:?...}` with a `USER:PASS`
placeholder and nothing in the file pins the role; `.env.example` is likewise
`USER:PASSWORD`. Whether RLS actually holds in a deployment therefore depended
on the operator reading the runbook, not on anything the system enforced.

That is now closed two ways: the app **refuses to start** in production when
`current_user` is a superuser or has `BYPASSRLS` (fail-closed,
`app/db/runtime_role.py`, tested), and the compose template, the runbook and the
new CI job all name `helix_runtime` explicitly.

---

## 1. Which role runs what — quoted lines

### Runtime (the application)

`backend/docker-compose.prod.yml:75` and `:189` (the `api` and `retention`
services; `:189` is the retention worker reusing the same DSN):

```yaml
      DATABASE_URL: ${DATABASE_URL:?Set DATABASE_URL=postgresql+asyncpg://helix_runtime:PASS@db:5432/DBNAME}
```

`backend/docker-compose.prod.yml:42` — the database container's own identity,
which is the **owner/migrator**, not the runtime role:

```yaml
      POSTGRES_USER: ${POSTGRES_USER:?Set POSTGRES_USER}
```

`.env.example:15` (root, `ENVIRONMENT=production` at line 33):

```
DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@HOST:5432/DBNAME
```

`backend/.env.example:9` (`ENVIRONMENT=development` at line 81):

```
DATABASE_URL=postgresql+asyncpg://REPLACE_WITH_DB_USER:REPLACE_WITH_DB_PASSWORD@localhost:5432/DBNAME
```

Neither `.env.example` pins a role. `backend/app/core/config.py:31-32,63-64`
carries a development default that production rejects:

```python
# Development-only DATABASE_URL default; rejected in production.
_DEFAULT_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5432/aiccp"
```

and `config.py:572-586` rejects empty, `postgres:postgres@` and loopback DSNs in
production. **It does not reject a superuser or `BYPASSRLS` role** — that was the
gap.

### Migrations

`docs/PHASE_4_2_PRODUCTION_ROLLOUT_RUNBOOK.md:17-21`:

```
| `helix_migrator` | Alembic upgrades, RLS policy creation, verifier ownership | Owns schema objects, LOGIN, may be superuser **only** in the migration window |
| `helix_runtime` | Normal application + tool/approval sessions | `NOLOGIN`, `NOSUPERUSER`, `NOBYPASSRLS`, DML-only, no table ownership |
```

and `:30-33`:

```
- Application connects as a login role that may `SET ROLE helix_runtime`; the login role must not inherit privileged roles.
- Verify: `SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname IN (...)`.
```

The smoke stack already did the split correctly — `backend/docker-compose.smoke.yml`
`api-env` uses `postgresql+asyncpg://helix_runtime:rt@db:5432/ecc`, and the
`migrate` service uses `postgresql+asyncpg://postgres:pg@db:5432/ecc` +
`alembic upgrade head`.

### The fail-closed startup guard (new)

`backend/app/db/runtime_role.py`:

```python
ROLE_QUERY = "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"


async def assert_runtime_role_safe(conn: AsyncConnection) -> None:
    row = (await conn.execute(text(ROLE_QUERY))).first()
    if not row or row[0] or row[1]:
        raise RuntimeError(f"main database runtime role is unsafe: {row}")
```

`backend/app/main.py` lifespan, production branch only:

```python
    if settings.is_production:
        from app.db import engine
        from app.db.runtime_role import assert_runtime_role_safe

        async with engine.connect() as conn:
            await assert_runtime_role_safe(conn)
```

Behaviour:

| Connected role | Result |
|---|---|
| `rolsuper=f`, `rolbypassrls=f` (e.g. `helix_runtime`, directly or via `SET ROLE`) | starts |
| `rolsuper=t` | `RuntimeError`, app does not start |
| `rolbypassrls=t` | `RuntimeError`, app does not start |
| role row missing / unreadable | `RuntimeError` — a missing row is **not** treated as safe |

`current_user` is used deliberately: it resolves to `helix_runtime` both when the
app logs in as it directly and when it logs in as `helix_app` and `SET ROLE`s into
it, so one check covers both runbook shapes. The guard is a no-op outside
`ENVIRONMENT=production`; development and the superuser test suite are unaffected.

### Compose and runbook updated

- `backend/docker-compose.prod.yml`: `api` and `retention` comments now name the
  least-privilege login and point at `app/db/runtime_role.py` and runbook §4; the
  `db` service comment marks `POSTGRES_USER` as the owner/migrator identity,
  explicitly not the runtime role.
- `docs/PHASE_4_2_PRODUCTION_ROLLOUT_RUNBOOK.md`: new **"R13-G — enforced at
  startup"** paragraph after the §1 role rules, and §8's startup check now reads
  "`rolsuper=false`, `rolbypassrls=false` (enforced by `app/db/runtime_role.py`, R13-G)".

---

## 2. The runtime-role CI leg

### What the existing "under helix_runtime" step actually runs

The `smoke` job's step **"Assert authentication under helix_runtime"** is a shell
heredoc, not pytest. It **runs no test file**. It seeds one tenant and one user
through the owner DSN, then makes **8 assertions with `urllib`** against the
running stub-provider stack, whose app is connected as `helix_runtime`:

```
PASS  POST /auth/token (tenant-scoped) — HTTP 200
PASS  GET /auth/me — HTTP 200
PASS  identity matches
PASS  POST /auth/token (no tenant) — HTTP 200
PASS  cross-tenant login refused — HTTP 401
PASS  POST /auth/token/refresh — HTTP 200
PASS  POST /auth/logout — HTTP 204
PASS  revoked refresh token refused — HTTP 401
```

So the pre-existing coverage was: sign-in, `/auth/me`, tenant identity, refresh,
logout, revoked-refresh — **8 checks, zero pytest cases**. No write-side RLS, no
catalog-driven table coverage, no fixture guard.

### The new job (the old one is kept)

`.github/workflows/ci.yml` gains `runtime-role` between `verify` and `smoke`:

- Postgres `pgvector/pgvector@sha256:484e83…` and Redis services, database
  `aiccp_test`.
- Migrations run as the **owner** (`postgres:pg`).
- The runtime login is created with the runbook's literal shape:

  ```sql
  CREATE ROLE helix_app LOGIN PASSWORD 'app' NOSUPERUSER NOBYPASSRLS NOREPLICATION;
  GRANT helix_runtime TO helix_app;
  ALTER ROLE helix_app SET role = helix_runtime;
  ```

  `helix_runtime` itself stays `NOLOGIN`, exactly as migration `217a` creates it
  and as `tests/test_rls_integration.py` asserts; the app logs in as `helix_app`
  and `SET ROLE`s in, so `current_user` is `helix_runtime`.
- `HELIX_RUNTIME_INTEGRATION=1`, so the new suite is collected here and ignored
  everywhere else.
- Step **"Runtime-role integration suite"** runs:

  ```
  pytest tests/test_runtime_role_integration.py tests/test_runtime_role_guard.py \
         tests/test_cross_tenant_matrix.py -q
  ```

### Counts on the head commit (`b4e8677`, run `47926497880`)

| Job | Tests | Result |
|---|---|---|
| `verify` (superuser suite) | **1181 passed, 11 skipped**, 0 failed | success |
| `runtime-role` (`helix_runtime`) | **90 passed**, 0 failed (13 runtime-role integration + 4 startup-guard unit + 73 cross-tenant matrix) | success |
| `smoke` (stub-provider production boot) | 8/8 auth checks + health + egress isolation | success |

The skip count is unchanged at 11 (ceiling `MAX_TEST_SKIPS=11`); the new
runtime-role file is `collect_ignore`d in the superuser run, so it neither runs
there nor consumes a skip. `verify` moved 1170 → 1181 passed because the two new
unit-test files (4 + 7) run there.

### Database rename in CI

The CI database was renamed `aiccp` → `aiccp_test` in every service, health check,
DSN and Alembic step so the new N17 guard (§3) permits the destructive teardown
without weakening the guard. `grep aiccp` now matches only `aiccp_test`.

---

## 3. N17 — the destructive fixture is guarded

`backend/tests/conftest.py` session fixture `async_engine` runs
`Base.metadata.create_all` and, at session end, `drop_all` against
`TEST_DATABASE_URL`. It now calls `_assert_destructive_test_database_allowed(url)`
first.

Behaviour:

| `TEST_DATABASE_URL` | Result |
|---|---|
| in-memory SQLite (`sqlite+aiosqlite:///:memory:`) | allowed (inherently throwaway) |
| name ends `_test` (`aiccp_test`, `helix_n12v_test`) | allowed |
| `HELIX_ALLOW_DESTRUCTIVE_TEST_DB=1` **and** name contains `test` | allowed |
| `aiccp`, `production`, `test_aiccp` (prefix, not suffix) | **aborted** with a `RuntimeError` naming the database and the two escape hatches |

The error text states that the fixture runs create_all/drop_all and would destroy
data. Contributor note added to `backend/README.md`:

> The session fixture drops every table on exit, so it refuses to run unless the
> test database name ends in `_test` (or `HELIX_ALLOW_DESTRUCTIVE_TEST_DB=1` is
> set and the name still contains `test`). Never point `TEST_DATABASE_URL` at a
> pilot or production database.

Tests: `backend/tests/test_destructive_fixture_guard.py`, 7 cases —
`test_throwaway_databases_are_allowed[3]`,
`test_non_throwaway_databases_are_refused[3]`,
`test_opt_in_still_requires_test_in_the_name`.

---

## 4. N15 — permanent write-side tests

`backend/tests/test_runtime_role_integration.py`, 13 tests, run as the runtime
login against real Postgres. The table list is **generated from the catalog**, so
a new table is covered automatically instead of silently skipped:

- writable tables = `information_schema.role_table_grants` where the privilege is
  `INSERT`/`UPDATE`/`DELETE`, intersected with tables that have a `tenant_id`
  attribute (`information_schema.columns`);
- required columns and their types come from `information_schema.columns`, so
  probe rows are built from the schema rather than hard-coded;
- `SELECT`-only tenant tables are asserted to deny `INSERT` by **privilege**.

Tests:

| Test | Asserts |
|---|---|
| `test_runtime_role_is_least_privilege` | role is NOSUPERUSER/NOBYPASSRLS and not a table owner |
| `test_guard_allows_runtime_and_refuses_owner` | startup guard passes for `helix_runtime`, raises for the owner |
| `test_login_success` | tenant-scoped sign-in returns a token pair |
| `test_login_wrong_password` | 401 |
| `test_login_unknown_user` | 401 |
| `test_login_deactivated_user` | 401 |
| `test_refresh_rotation_and_replay_detection` | rotated token works once; replay refused |
| `test_logout_revokes_refresh` | logout then refresh → 401 |
| `test_cross_tenant_access_token_refused` | tenant-B token cannot read tenant-A |
| `test_forged_context_sees_no_users` | forged HMAC context sees 0 rows |
| `test_writable_tenant_tables_enforce_write_side_rls` | per writable tenant table: cross-tenant read = 0, `UPDATE`/`DELETE` affect 0 rows, mismatched `tenant_id` `INSERT` raises `InsufficientPrivilegeError` (WITH CHECK), forged and absent context see 0 |
| `test_non_writable_tenant_tables_deny_insert` | `SELECT`-only tenant tables deny `INSERT` |
| `test_checkpoint_tables_enforce_thread_prefix_rls` | checkpoint tables enforce the thread-id prefix policy |

`backend/tests/test_runtime_role_guard.py`, 4 unit tests, cover the startup guard
without a database: safe role allowed; superuser refused; `BYPASSRLS` refused;
unreadable/missing row refused.

---

## 5. N8 and N13 — holds, as instructed

### N8 — sizes and digests (nothing was downloaded)

The two pinned speech assets, measured without pulling either file:

| Asset | Size | sha256 | Provenance |
|---|---|---|---|
| `libtashkeel_model.ort` | **10,261,536 bytes** (9.79 MiB) | `9f27090af3e0f661913af048a739632a3f577b3233512551d8c90580ccad4aa8` | `piper-phonemize` 1.1.0 wheel RECORD (identical in all six Linux wheels), cross-checked against a local copy whose **md5 `f0f21a44d226cd86430ddeaecea13125` matches the value recorded in R10-F** |
| `ar_JO-clartts-medium.onnx` (Piper voice) | **63,221,984 bytes** | `51b34b7b88800a6c76ec6e7ea9a6f968b7c8a76803ca7cf4410b0fc801bc8a09` (recorded in R10-F from the downloaded file) | `speaches-ai/piper-ar_JO-clartts-medium` snapshot `97d1657b…` |

Caveat the owner should see: the upstream `rhasspy/piper-voices` copy of the same
voice reports the same length (63,221,984 bytes) but a different LFS sha256
(`4425e9e552b16229d344454533ccbb123eda41c8ab27f10374d0219596819337`). The two
mirrors are not byte-identical at equal size, so **whichever source the owner
authorizes must be pinned by that source's digest**, not by the size.
`speaches-ai/piper-ar_JO-clartts-medium` answered `401` to unauthenticated
metadata requests, so its digest could only be taken from the R10-F record.

Both assets are well under the ~200 MB threshold. **No download was performed;
N8 stays OPEN and E1 stays OPEN** until the owner writes approval in `AGENTS.md`.

### N13 — hold

Not implemented. Per the brief, N13 waits for the owner's written decision in
`AGENTS.md` §1; on that decision the implementation is exactly option 1 (tenant
identifier at sign-in plus a narrow `SECURITY DEFINER` lookup returning only a
tenant id, equalised timing and throttling for unknown tenants, `REVOKE SELECT`
on `tenants` from the runtime role, a new migration with tests, and
`restore_rehearsal.sh` re-run unmodified). Nothing was changed for N13.

---

## 6. Commits and CI

| Commit | Subject |
|---|---|
| `5b5063a` | `fix(startup): extract and test the production runtime-role guard (R13-G)` |
| `860c891` | `fix(startup): type the runtime-role guard connection (R13-G)` |
| `d77d7ee` | `test(tests): refuse the destructive session fixture on a non-throwaway DB (R13-G)` |
| `894e3ff` | `test(rls): permanent runtime-role write-side and login suite (R13-G)` |
| `b4e8677` | `ci(runtime-role): run the integration suite as helix_runtime (R13-G)` |

CI run `47926497880` on `b4e8677`: **success** — `verify`, `runtime-role`, `smoke`.

Local verification before pushing: 24/24 new tests pass (13 + 4 + 7); 167 passed
on the sqlite auth/guard subset; `ruff check app/ tests/` clean;
`ruff format --check` 200 files formatted; `mypy app` clean (108 files).

## 7. Limits of this evidence

- The runtime-role suite runs against a **freshly migrated throwaway database**,
  not a production clone.
- The N8 digests come from upstream metadata and one local file (md5-matched to
  R10-F); the model itself was not fetched, so the wheel's sha256 is verified
  against its own RECORD, not against a re-download.
- `verify` still runs as a superuser by design; only the new job runs under the
  least-privilege role.

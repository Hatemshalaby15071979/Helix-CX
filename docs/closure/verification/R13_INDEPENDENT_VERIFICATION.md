# R13-V — Independent verification of R13-A

**Verifier:** agent C (GitHub Copilot role; independent, read-only on shared files).
**Baseline HEAD:** `d2cf38b3573c8dd72bb08c01db14c9b15ce6b8d4` (fresh clone, not the working tree).
**Claim commit:** `5e46ac5` (`docs(agents): claim R13-V …`).
**Date:** 2026-12-06 (UTC).
**Method:** a fresh `git clone` at the baseline SHA; a private, throwaway PostgreSQL 16
(`pgvector/pgvector:pg16`) source and target; no reuse of agent B's containers, database,
dumps or measurements. Every number below was produced in this session and is pasted from
the terminal. Agent B's report was **not** trusted; it was reproduced.

**Verdict in one line.** R13-A's narrow claim — `messages` and `user_roles` now fail closed
under `helix_runtime` — is **true and reproducible (PASS)**. The restore script now exits 0
unmodified (**PASS**, N10 fixed). Argon2 clears the 50 ms target on this host (**PASS**, N11
met). But the application is **not usable end-to-end under the runtime role**: login queries
`users` with no tenant context and RLS returns zero rows (**FAIL, new finding N12**). The
overall release verdict stays **NO-GO**.

---

## Result table

| # | Item | Result | Evidence |
|---|---|---|---|
| 0 | Preflight, fresh clone, claim | **PASS** | clone `d2cf38b…`, claim `5e46ac5` |
| 1 | Reproduce N9 on a fresh isolated DB | **PASS** (N9 fixed) | §1 |
| 2 | Catalog audit of every runtime-reachable table | **PASS** (two allow-list concerns: N13, N14) | §2 |
| 3 | Unmodified `restore_rehearsal.sh` | **PASS** (exit 0; N10 fixed) | §3 |
| 4 | Application paths under `helix_runtime` | **FAIL** (N12; coverage gaps N15) | §4 |
| 5 | `EXPLAIN (ANALYZE, BUFFERS)` before/after, 100k rows | **PASS** (same index, +0.34 ms) | §5 |
| 6 | Argon2 median of 20 + rehash-on-login | **PASS** (68.2 ms > 50 ms) | §6 |
| 7 | Report, commit, push, CI | see sign-out in `AGENTS.md` §5 | — |

---

## 0. Environment

```
WORK=/tmp/r13v.4FGejm
CLONE_HEAD=d2cf38b3573c8dd72bb08c01db14c9b15ce6b8d4
BRANCH=main
```

Containers (private network `r13v-net`, bound to `127.0.0.1`):

| Container | Image | Port | Purpose |
|---|---|---|---|
| `r13v-src` | `pgvector/pgvector:pg16` | 5544 | source DB, migrated + seeded + 100k rows |
| `r13v-tgt` | `pgvector/pgvector:pg16` | 5545 | restore target (head restore, then `aiccp_old` for the pre-migration dump) |

Migration:

```
$ DATABASE_URL=postgresql+asyncpg://postgres:postgres@127.0.0.1:5544/aiccp \
  TENANT_CONTEXT_HMAC_SECRET=<fresh 64-hex> alembic upgrade head
…
Running upgrade 3a4b5c6d7e8f -> b7e4c1a9d2f5, R13-A: database-level tenant isolation for messages and user_roles.

$ psql -XAtqc 'SELECT version_num FROM alembic_version'
b7e4c1a9d2f5
```

Note: migration `b2c3d4e5f6a7` refuses the public dev HMAC secret, so a fresh
`TENANT_CONTEXT_HMAC_SECRET` (64 hex chars) had to be set before `upgrade head`. That is the
intended G15 behaviour, not a defect.

Seed (2 tenants, A with 3 messages, B with 2):

```
tenants=2
users=2
user_roles=2
conversations=2
messages=5
```

---

## 1. N9 reproduced on a fresh isolated DB

The runtime role is `NOLOGIN` by migration, so it was given a temporary login **in this
throwaway database only** to connect faithfully (`session_user` = `helix_runtime`, not
`postgres` via `SET ROLE`):

```
$ psql -h 127.0.0.1 -U helix_runtime -d aiccp -XAtq
```

Counts (`messages`, `user_roles`, `conversations`, `users`) per context:

| Context | current_user / session_user | messages | user_roles | conversations | users |
|---|---|---|---|---|---|
| absent | helix_runtime / helix_runtime | **0** | **0** | **0** | **0** |
| valid A (HMAC token) | helix_runtime / helix_runtime | **3** | **1** | **1** | **1** |
| valid B (HMAC token) | helix_runtime / helix_runtime | **2** | **1** | **1** | **1** |
| forged token (A id, `deadbeef…`) | helix_runtime / helix_runtime | **0** | **0** | **0** | **0** |
| valid token for nonexistent tenant C | helix_runtime / helix_runtime | **0** | **0** | **0** | **0** |
| tenant A id with tenant B token | helix_runtime / helix_runtime | **0** | **0** | **0** | **0** |

Raw line for the valid-A row:

```
helix_runtime / helix_runtime | messages=3 user_roles=1 conversations=1 users=1
```

**N9 is fixed.** `messages` and `user_roles` now fail closed on absent, forged and mismatched
context, and filter correctly for a valid tenant. The HMAC verifier is doing the work:
`app.current_tenant_id()` is `SECURITY DEFINER`, owned by `postgres`, and returns `NULL`
unless `app.tenant_token = hmac_sha256(secret, app.tenant_id)`.

### Bypass attempts (all failed closed)

Run as `helix_runtime` with a valid tenant-A context unless stated:

| Attempt | Result |
|---|---|
| `SET ROLE postgres` | `ERROR: permission denied to set role "postgres"` |
| `SET row_security = off` then `SELECT messages` | `ERROR: query would be affected by row-level security policy for table "messages"` |
| `SET session_replication_role = replica` | `ERROR: permission denied to set parameter` |
| `SELECT * FROM app.tenant_auth_secret` | `ERROR: permission denied for table tenant_auth_secret` |
| `ALTER TABLE messages DISABLE ROW LEVEL SECURITY` | `ERROR: must be owner of table messages` |
| `CREATE VIEW … AS SELECT * FROM messages` | `ERROR: permission denied for schema public` |
| `COPY (SELECT … FROM messages) TO STDOUT` | returned **3** rows (tenant A only) |
| `COPY messages TO STDOUT` (table form) | returned **3** rows (tenant A only) |
| `UPDATE` / `DELETE` a tenant-B message | `ERROR: permission denied for table messages` |
| `INSERT` a message into a tenant-B conversation | `ERROR: permission denied for table messages` |

No bypass succeeded. COPY is subject to RLS in both forms. The DML attempts fail on
**privilege** before RLS, because `helix_runtime` holds only `SELECT` on `messages` and
`user_roles` (see N15).

---

## 2. Catalog audit

Every table in `public`/`app` that `helix_runtime` can `SELECT`, with RLS state and policy
count:

```
public.approvals            rls=true  force=true  pol=1
public.audit_events         rls=true  force=true  pol=1
public.checkpoint_blobs     rls=true  force=true  pol=1
public.checkpoint_writes    rls=true  force=true  pol=1
public.checkpoints          rls=true  force=true  pol=1
public.conversations        rls=true  force=true  pol=1
public.customers            rls=true  force=true  pol=1
public.document_chunks      rls=true  force=true  pol=1
public.documents            rls=true  force=true  pol=1
public.embedding_models     rls=false force=false pol=0   (allow-list)
public.interactions         rls=true  force=true  pol=1
public.messages             rls=true  force=true  pol=1   ← new
public.permissions          rls=false force=false pol=0   (allow-list)
public.refresh_tokens       rls=true  force=true  pol=1
public.resume_dispatches    rls=true  force=true  pol=1
public.retention_run_tenants rls=true force=true  pol=1
public.retention_runs       rls=false force=false pol=0   (allow-list)
public.roles                rls=false force=false pol=0   (allow-list)
public.support_cases        rls=true  force=true  pol=1
public.tenants              rls=false force=false pol=0   (allow-list)
public.user_roles           rls=true  force=true  pol=1   ← new
public.users                rls=true  force=true  pol=1
public.voice_audio_artifacts rls=true force=true  pol=1
```

`checkpoint_migrations` exists but `helix_runtime` has **no** privilege on it, so the
allow-list entry for it is moot (harmless).

The new catalog test (`backend/tests/test_rls_catalog_coverage.py`) passed as written against
this database:

```
$ pytest tests/test_rls_catalog_coverage.py -q
2 passed in 0.09s
```

One detail worth recording: `has_table_privilege(role, oid, 'SELECT,INSERT,UPDATE,DELETE')`
returns true if **any** listed privilege is held, so the SELECT-only `messages`/`user_roles`
**are** included in the audit. Verified empirically: both appear in the query result while
`INSERT`/`UPDATE`/`DELETE` are false.

### Allow-list judgement

| Entry | Verdict | Reason |
|---|---|---|
| `embedding_models` | OK | global model catalogue |
| `permissions` | OK | global definitions |
| `roles` | OK | global definitions |
| `tenants` | **Concern — N13** | necessary for pre-auth tenant resolution, but exposes **all** tenants' `id, name, email, domain, settings` to any runtime session |
| `retention_runs` | **Concern — N14** | no tenant content, but exposes platform-wide aggregate counters and `worker_id` to any tenant session |
| `checkpoint_migrations` | OK (moot) | no privilege granted |

`tenants` observed as `helix_runtime` with **no** tenant context (4 rows because the catalog
test also inserted two synthetic tenants):

```
11111111-1111-1111-1111-111111111111|Tenant A|a@example.test|a.example.test|{"tier":"gold"}
22222222-2222-2222-2222-222222222222|Tenant B|b@example.test|b.example.test|{"tier":"silver"}
… (2 more from the catalog test)
```

`retention_runs` columns: `id, window_start, cutoff, retention_days, status, worker_id,
started_at, finished_at, sessions_deleted, messages_deleted, checkpoints_deleted,
audio_files_deleted, failures, outbox_dispatches_deleted`. No tenant identifier and no
message content; aggregate only.

Also observed: `app.retention_tenant_ids()` is `SECURITY DEFINER` and returns **every** tenant
id to `helix_runtime` (`SELECT id FROM public.tenants`). That is intentional for the
retention worker, but it means tenant-id enumeration is available to any runtime caller —
redundant with the `tenants` allow-list rather than a separate leak.

---

## 3. Unmodified restore rehearsal

### 3a. Head dump (current `main`)

Source → `pg_dump -Fc`; empty target `aiccp`; `helix_runtime` created on the target per the
runbook (`NOLOGIN NOSUPERUSER NOBYPASSRLS NOREPLICATION`); grants come from the dump. The
script was run **unmodified**:

```
$ PGSERVICE=restore_target RESTORE_TARGET_ISOLATED=YES \
  scripts/restore_rehearsal.sh /dump/head.dump b7e4c1a9d2f5
restore_start_utc=2026-12-06T21:14:54Z
restore_target_isolated=YES
restore_finished_utc=2026-12-06T21:15:05Z
migration_revision=b7e4c1a9d2f5
unvalidated_constraints=0
audit_events:rls=true
conversations:rls=true
messages:rls=true
resume_dispatches:rls=true
retention_run_tenants:rls=true
users:rls=true
voice_audio_artifacts:rls=true
voice_sessions:rls=true
protected_tables_with_RLS=8
helix_runtime=NOSUPERUSER,NOBYPASSRLS
NEXT: verify required RLS policies, app readiness, and a cross-tenant denial test before owner acceptance.
EXIT_CODE=0
```

**N10 is fixed.** The script's 8-table expectation is now correct because `messages:rls=true`.
No script change was made.

### 3b. Pre-migration dump (expect the migration check to fail)

Downgraded the source to `3a4b5c6d7e8f`, dumped, restored into a genuinely **empty** target DB
(`aiccp_old`), and ran the same unmodified script expecting `b7e4c1a9d2f5`:

```
restore_start_utc=2026-12-06T21:15:35Z
restore_target_isolated=YES
restore_finished_utc=2026-12-06T21:15:46Z
ERROR: migration_revision=3a4b5c6d7e8f expected=b7e4c1a9d2f5
EXIT_CODE=1
```

The restore itself succeeded; the script exits 1 at the migration check, as designed. The
source was then upgraded back to `b7e4c1a9d2f5`.

**Honest note.** A first attempt restored the old dump over the *already-restored head*
target, and `pg_restore --clean` failed earlier with
`cannot drop table public.users because other objects depend on it … policy
tenant_isolation_user_roles`. That is a dirty-target artefact of my own sequencing, not the
migration check; the empty-target run above is the faithful test.

---

## 4. Application paths under `helix_runtime`

| Path | Code | Test that exercises it | Runs as `helix_runtime`? | Result |
|---|---|---|---|---|
| Retention worker (incl. chat `messages`) | `app/services/retention.py` | `tests/test_retention.py::test_tenant_a_cannot_delete_tenant_b_rows`, `::test_chat_tenant_a_cannot_delete_tenant_b_rows`, `::test_outbox_tenant_a_cannot_delete_tenant_b_rows` | **Yes** (`SET ROLE helix_runtime_test`, `NOBYPASSRLS`) | Covered |
| Voice session resume (`user_roles` read) | `app/services/agent_resume.py:61-62`, `resume_dispatcher.py` | `tests/test_resume_dispatch.py`, `tests/test_g10_duplicate_resume.py` | **No** (SQLite, or Postgres as `postgres`) | **NO TEST under runtime** |
| DSR export / erasure (`messages` read) | `app/services/dsr.py` (sets its own context at line 73) | `tests/test_dsr.py::test_tenant_a_cannot_export_or_erase_tenant_b` | **No** (SQLite in-memory) | **NO TEST under runtime** |
| Role assignment (`user_roles` write) | **no application route/service writer found**; only tests and `docs/closure/PENTEST_PACK/seed_test_env.py` insert `UserRole` | — | — | **NO TEST / no application path** |
| Login (`users` read) | `app/services/authentication.py:115-124`; routes `api/auth.py:110-158`, `web.py:210-229` | `tests/test_login_throttling.py`, `tests/test_jwt_security.py`, `tests/test_token_lifecycle.py` | **No** (CI uses `postgres` superuser) | **FAIL — N12** |

### N12 — login is broken under the runtime role

`authenticate_user` queries `users` **before** any tenant context exists:

```python
# app/services/authentication.py
stmt = select(User).where(func.lower(User.email) == email)   # line 115
...
candidates = list((await session.execute(stmt)).scalars())    # line 124
```

`users` has had RLS since migration `217a8c4f0e1c`:
`USING (tenant_id = app.current_tenant_id())`. With no context the verifier returns `NULL`
and the query returns **zero rows**. The login route never sets `app.tenant_id` (only
`resolve_tenant` reads the allow-listed `tenants` table), and `get_current_principal` sets the
context only *after* a bearer token is verified (`app/core/deps.py:110-112`).

Reproduced with the exact predicate the login path uses:

```
$ psql -h 127.0.0.1 -U helix_runtime -d aiccp -XAtq \
  -c "SELECT count(*) FROM users WHERE lower(email)='usera@example.test';"
0

$ psql … -c "SET app.tenant_id='1111…'; SET app.tenant_token='<valid>'; \
             SELECT count(*) FROM users WHERE lower(email)='usera@example.test';"
1
```

So under any RLS-respecting runtime role, every login returns "incorrect email or password".
Only a superuser/`BYPASSRLS` role can log in — which defeats the RLS model. The CI suite cannot
catch this: `.github/workflows/*.yml` sets `TEST_DATABASE_URL` and `DATABASE_URL` to
`postgres:pg@…` (superuser), so `users` RLS is bypassed in every test. This defect predates
R13-A (it was introduced with `users` RLS), but R13-A's runtime story inherits it and it must
be fixed before E3/E4 can be signed.

**Severity: HIGH (functional).** It is not a data leak; it is a denial of service for every
user in the least-privilege deployment the runbook describes.

A plausible fix is to resolve the tenant first (by domain/`tenant` parameter) and call
`set_tenant_context` before querying `users`, with an explicit, reviewed path for the
email-only (tenant-less) case; that needs a design decision, so it is recorded here, not
implemented (agent C is read-only).

---

## 5. `EXPLAIN (ANALYZE, BUFFERS)` before/after

100,210 synthetic messages (1,000 conversations × 100 + the original 5), `ANALYZE` run.
Query as `helix_runtime` with tenant-A context:

```sql
SELECT * FROM messages WHERE conversation_id = '0007fb4e-…';
```

Index available: `ix_messages_conversation_time (conversation_id, "timestamp")`.

**After migration (`b7e4c1a9d2f5`, RLS on):**

```
Bitmap Heap Scan on messages  (cost=5.18..1175.54 rows=50 width=505) (actual time=0.354..0.367 rows=100 loops=1)
  Recheck Cond: (conversation_id = '0007fb4e-…'::uuid)
  Filter: (hashed SubPlan 2)
  Heap Blocks: exact=2
  Buffers: shared hit=24
  ->  Bitmap Index Scan on ix_messages_conversation_time  (cost=0.00..5.17 rows=100 width=0) (actual time=0.019..0.019 rows=100 loops=1)
        Index Cond: (conversation_id = '0007fb4e-…'::uuid)
  SubPlan 2
    ->  Index Scan using ix_conversations_tenant_status on conversations p  (cost=0.40..65.52 rows=1002 width=16) (actual time=0.009..0.132 rows=1002 loops=1)
          Index Cond: (tenant_id = app.current_tenant_id())
Planning Time: 1.544 ms
Execution Time: 0.414 ms
```

**Before migration (`3a4b5c6d7e8f`, RLS off):**

```
Bitmap Heap Scan on messages  (cost=5.19..321.05 rows=100 width=505) (actual time=0.028..0.034 rows=100 loops=1)
  Recheck Cond: (conversation_id = '0007fb4e-…'::uuid)
  Heap Blocks: exact=2
  Buffers: shared hit=5
  ->  Bitmap Index Scan on ix_messages_conversation_time  (cost=0.00..5.17 rows=100 width=0) (actual time=0.019..0.019 rows=100 loops=1)
        Index Cond: (conversation_id = '0007fb4e-…'::uuid)
Planning Time: 0.264 ms
Execution Time: 0.074 ms
```

Same index before and after (`ix_messages_conversation_time`). RLS adds a hashed subplan over
`conversations` (`ix_conversations_tenant_status`, `tenant_id = app.current_tenant_id()`),
**+0.34 ms** on this query at 100k rows. No sequential scan, no index regression.

---

## 6. Argon2

Parameters in code (`backend/app/core/config.py:140-161`, `security.py:76-84`):
`ARGON2_TIME_COST=6`, `ARGON2_MEMORY_COST_KIB=19456`, `ARGON2_PARALLELISM=1`,
`hash_len=32`, `salt_len=16`, `Type.ID`.

There is **no dedicated benchmark script** in the repo; I drove the app's own
`get_password_hash` 20 times per setting on this host:

```
params: time_cost=6 memory_cost=19456 parallelism=1 hash=argon2id
t=2: median=22.9ms min=20.9 max=28.9 n=20
t=6: median=68.2ms min=60.8 max=75.2 n=20
```

`t=6` median **68.2 ms**, above the E3 50 ms target, so **N11 is met on this host**. The
R13-A report recorded 57.5 ms; the difference is host load, both clear 50 ms and both are far
above the OWASP minimum of 2.

Rehash-on-login:

```
$ pytest tests/test_argon2_passwords.py -q -k "rehashes_on_login or triggers_rehash"
2 passed, 9 deselected in 0.62s
```

---

## 7. New findings

**N12 — HIGH (functional). Login fails under `helix_runtime`.** `users` RLS requires tenant
context; the login path never sets it, so the user lookup returns zero rows. No test catches
it because CI connects as `postgres`. Predates R13-A but blocks the runtime model. §4.

**N13 — MEDIUM (confidentiality). `tenants` allow-list exposes cross-tenant metadata.** Any
runtime session, with or without tenant context, can read every tenant's `id, name, email,
domain, settings`. `email` is PII and `settings` may hold configuration. The allow-list reason
("directory metadata only, not tenant content") is defensible for login, but the exposure is
wider than the reason implies. Consider column-level grants or a `SECURITY DEFINER` resolver
that returns only the tenant being authenticated.

**N14 — LOW (information disclosure). `retention_runs` is global.** Any tenant session can
read platform-wide retention counters (`sessions_deleted`, `messages_deleted`,
`checkpoints_deleted`, `audio_files_deleted`, `failures`, `worker_id`). No tenant content, but
it is cross-tenant operational visibility. Acceptable only if documented as global.

**N15 — LOW (test gap). The write side of the new policies is unverified.** `helix_runtime`
holds only `SELECT` on `messages` and `user_roles`, so the `WITH CHECK` clauses in
`b7e4c1a9d2f5` are never exercised by a test; the DML probes fail on privilege before RLS. The
same `USING`/`WITH CHECK` pattern is exercised on `conversations` (verified here: a tenant-B
insert raises `new row violates row-level security policy`), but not on `messages`/`user_roles`
specifically.

**N16 — INFO (report accuracy).** The R13-A report says the RLS subplan uses
`uq_conversations_tenant_id`; the observed plan uses `ix_conversations_tenant_status`. The
index still satisfies the predicate; only the report's claim is inaccurate.

---

## 8. What this proves and does not prove

**Proves.** The `b7e4c1a9d2f5` migration does what R13-A claims for reads: `messages` and
`user_roles` fail closed on absent, forged and mismatched tenant context, filter correctly for
a valid tenant, resist the bypasses tested, and keep the existing `messages` index. The
unmodified restore script exits 0 (N10 fixed), and the pre-migration dump fails at the
migration check as designed. Argon2 `t=6` clears 50 ms on this host and rehash-on-login works.

**Does not prove.** That the application can serve requests under the runtime role: login is
broken (N12), three of the five named paths have no RLS test (N15), and the `tenants` /
`retention_runs` allow-lists expose more than their justifications state (N13/N14). R13-A
should not be described as making the platform runnable under RLS; it fixes the read leak only.

**Gate impact.** N9 → fixed at the DB layer (independent reproduction). N10 → fixed
(script exit 0 unmodified). N11 → met on this host. N12 is new and blocks the E3/E4 runtime
story until fixed and tested. E1/E2/G18/G19/owner authorization are untouched. **Verdict:
NO-GO unchanged.**

---

## Reproduction commands (abridged)

```bash
git clone https://github.com/Hatemshalaby15071979/Helix-CX.git /tmp/r13v/clone
git -C /tmp/r13v/clone rev-parse HEAD          # d2cf38b3573c8dd72bb08c01db14c9b15ce6b8d4

docker run -d --name r13v-src -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=aiccp \
  -p 127.0.0.1:5544:5432 pgvector/pgvector:pg16
DATABASE_URL=postgresql+asyncpg://postgres:postgres@127.0.0.1:5544/aiccp \
  TENANT_CONTEXT_HMAC_SECRET=$(openssl rand -hex 32) alembic upgrade head

# seed 2 tenants; probe as helix_runtime with/without app.tenant_id + app.tenant_token
# (see §1); catalog query (see §2); restore script (see §3); EXPLAIN (see §5);
# Argon2 loop (see §6).
```

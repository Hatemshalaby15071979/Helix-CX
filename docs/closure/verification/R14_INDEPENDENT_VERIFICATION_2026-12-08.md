# R14 — Independent verification by a fresh run (direct `helix_runtime`)

**Verifier:** OpenCode (Tinsel Alpha Free), independent verifier.
**Rule followed:** no prior verification report was read until steps 1–3 of this
run had finished. (The runbook, migrations, models and auth code were read —
they are the system under test, not prior reports. Prior records were opened
only for step 4, after my own measurements existed.)
**Date (UTC):** 2026-12-08, run 02:58:19–~03:04Z.
**Verdict in one line: N12 (login under the runtime role) is independently
CONFIRMED. The broader write-side claim is NOT confirmed — cross-tenant
foreign-key references are accepted, and own-tenant writes to `messages` /
`user_roles` (and consent/DSR/voice tables) are impossible as `helix_runtime`.**

| # | Area | Result |
|---|---|---|
| 1 | Login flow through the real HTTP API as `helix_runtime` | **PASS** (all refusal cases correct; two observations below, neither softened) |
| 2a | Cross-tenant `tenant_id` INSERT / UPDATE / DELETE on every writable RLS table | **PASS** — denied by `WITH CHECK`, or 0 rows |
| 2b | Tenant-A rows **referencing tenant-B entities** (FK mismatch) | **FAIL** — 11/11 accepted at SQL level; also accepted through the API (row persisted) |
| 2c | Bypass: `row_security=off`, `SET ROLE`, views, COPY | **PASS** — all denied / RLS-respecting |
| 2d | Own-tenant writes to SELECT-only / no-grant tables | **FAIL (functional)** — `messages` INSERT denied by privilege; API post-message returns HTTP 500 |
| 3 | Pre-auth query amplification (N13) | **CONFIRMED** — unknown-email login: 7 executes at 2 tenants → 151 at 50 tenants |
| 3b | Timing: unknown vs known | No usable enumeration gap for unknown-vs-known at N=2; **deactivated accounts are timing-distinguishable** (~1 Argon2 verify faster) — **FAIL (minor)** |
| 4 | Citations of the 5433 database / superseded-session commit | §1/PLAN/README rest on neither (**PASS**); historical PASS citations remain listed in §5 (**FAIL hygiene**); the a07a0bd N15 claim is **contradicted** by this fresh run (**FAIL**) |

Nothing below is softened. Where a first attempt failed because of my own
seed harness, both the failed attempt and the corrected rerun are recorded.
---

## 0. Setup (what was actually run)

- Fresh clone: `git clone --branch main <origin> /tmp/opencode/helix-verify-20261208`
  - **HEAD `3e1a0f734f1bc059d32e44d1af386e60c5bb6e35`** (also `origin/main` after `git fetch origin`; local workspace was clean at the same SHA).
- Fresh containers (created for this run, removed afterwards):
  - `helix-indep-verify-pg` — `pgvector/pgvector:pg16`, host `127.0.0.1:5445`, database `helix_verify_20261208`.
    `SELECT version()` → `PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1)`.
  - `helix-indep-verify-redis` — `redis:7-alpine`, host `127.0.0.1:6389` (login throttling).
  - The pre-existing containers on 5432/5433/5434/5439 were **not touched** (verified still up at cleanup; `r3-prod-only-mig` on 5433 untouched).
- Role creation, exactly per `docs/closure/E3_INFRASTRUCTURE_RUNBOOK.md` §5 line 185, as the owner (`postgres`):

  ```sql
  CREATE ROLE helix_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS NOREPLICATION;
  ```

  Result before migrations: `helix_runtime | rolsuper=f | rolbypassrls=f | rolcanlogin=f | rolreplication=f`.
- Migrations as owner: `alembic heads` → `b7e4c1a9d2f5 (head)` (single head);
  `alembic upgrade head` exit 0 from empty; `alembic current` → `b7e4c1a9d2f5 (head)`.
  (Tenant HMAC secret: a fresh random 32-byte hex generated for this run, given to
  both the migration and the app via a 0600 env file; the value is never printed here.)
- **Documented deviation (forced by the task):** the E3 runbook and migration
  `217a8c4f0e1c` create `helix_runtime` as **NOLOGIN** (the app is meant to reach
  it via `SET ROLE` from a login role). The task requires connecting *directly* as
  `helix_runtime`, so after migrations I ran
  `ALTER ROLE helix_runtime LOGIN PASSWORD '<redacted synthetic throwaway>';`
  `rolsuper`/`rolbypassrls`/`rolreplication` stayed `f`; only `rolcanlogin` changed `f→t`.
- Direct connection proof (inside the PG container loopback, and separately from
  the host/app):

  ```
  current_user   | session_user   | guc_tenant_id
  ---------------+----------------+---------------
  helix_runtime  | helix_runtime  |
  ```

  and from Python (host → published port, user `helix_runtime`):
  `connected current_user= ('helix_runtime', 'helix_runtime')`,
  `rolsuper/rolbypassrls/rolcanlogin = (False, False, True)`.
- App: uvicorn from the **fresh clone** (`app.main:app`, `127.0.0.1:8011`),
  `DATABASE_URL` user = `helix_runtime` (direct, no `SET ROLE`),
  `ENVIRONMENT=development`, embedding/chat startup probes disabled,
  fresh Redis for throttling. Startup log line (expected in dev):
  `[startup] agent checkpointer unavailable: permission denied for schema public`
  (the dev checkpointer tries DDL; production sets `run_setup=False` — see NOT RUN).
- Seed (synthetic only, as owner): tenants A (`11111111-…`, `alpha.test`) and B
  (`22222222-…`, `beta.test`); users alice (A), bob (B), `shared@shared.test` in
  **both** tenants (different passwords), inactive user (A), a dedicated
  refresh user (A); role `agent` assigned via `user_roles`; one customer,
  conversation, message, document+chunk, approval, audit event, interaction,
  support case, refresh token, resume dispatch, retention run+tenant rows,
  consent, DSR, voice session/ticket/artifact, and checkpoint rows per tenant.
  Seed counts are in Appendix A.
  - Harness disclosure: many timestamp/boolean columns have Python-side defaults
    only, so the throwaway DB was given `DEFAULT now()` / type defaults to allow
    raw-SQL seeding. No policy, grant, role or schema-shape change was made.
    One side effect bit me: `user_roles.expires_at` defaulted to `now()`, so
    seeded role assignments were instantly expired (`/me` roles `[]`,
    conversation routes 403). I fixed the seed rows to `expires_at=NULL` and
    **reran** that part; both attempts are in the raw logs (§1, cases 15c–h first
    attempt vs rerun). The expired-seed artifact is mine, not the app's.

### Catalog facts measured on the fresh DB (owner view)

- RLS enabled **and** forced (`relrowsecurity=t`, `relforcerowsecurity=t`) on 22 tables:
  approvals, audit_events, checkpoint_blobs, checkpoint_writes, checkpoints,
  consent_records, conversations, customers, document_chunks, documents,
  dsr_requests, interactions, messages, refresh_tokens, resume_dispatches,
  retention_run_tenants, support_cases, user_roles, users,
  voice_audio_artifacts, voice_connection_tickets, voice_sessions.
- No RLS: alembic_version, checkpoint_migrations, embedding_models,
  permission_roles, permissions, retention_runs, roles, **tenants**.
- Runtime (`helix_runtime`) grants (`relacl`):
  - Full DML (`arwd`): approvals, audit_events, checkpoint_blobs, checkpoint_writes,
    checkpoints, conversations, customers, document_chunks, documents,
    interactions, refresh_tokens, resume_dispatches, retention_run_tenants,
    support_cases, users, voice_audio_artifacts.
  - `arw` (no DELETE): retention_runs (global, no RLS).
  - SELECT only (`r`): embedding_models, messages, permissions, roles, **tenants**, user_roles.
  - **No grants at all:** consent_records, dsr_requests, voice_connection_tickets,
    voice_sessions, permission_roles, checkpoint_migrations.
- `app.current_tenant_id()`: owned by `postgres`, `prosecdef=t`,
  `search_path=pg_catalog, public, app`.
- `SELECT secret FROM app.tenant_auth_secret` as `helix_runtime` →
  `ERROR: permission denied for table tenant_auth_secret` (expected).

## 1. Real login flow through the API (as `helix_runtime`)

All calls are HTTP against the uvicorn above (`POST /api/v1/auth/token`,
form `username`/`password`, optional `?tenant=`). Redis throttle counters were
flushed between cases (fresh throwaway Redis; noted so the 10/min IP cap does
not mask results). Token values are redacted in the log; lengths/prefixes shown.

| Case | Expected | Actual | Verdict |
|---|---|---|---|
| 1a/1b success, unique email, no tenant param → `/auth/me` | 200 + identity A | 200; `/me` tenant A, `is_active=true` | **PASS** |
| 2 success with `?tenant=alpha.test` | 200 | 200 | **PASS** |
| 3 wrong password | 401 generic | 401 `Incorrect email or password` | **PASS** |
| 4 unknown user | 401 generic (same detail) | 401 `Incorrect email or password` | **PASS** |
| 5 deactivated user, correct password | 401 generic | 401 `Incorrect email or password` | **PASS** (timing in §3) |
| 6 ambiguous email, no tenant | 400 tenant required | 400 `This email exists in several tenants; supply the tenant parameter` | **PASS** |
| 7 ambiguous + tenant A + A password | 200, tenant A | 200; `/me` tenant A | **PASS** |
| 8 ambiguous + tenant B + B password | 200, tenant B | 200; `/me` tenant B | **PASS** |
| 9 ambiguous + tenant A + B's password | 401 | 401 generic | **PASS** |
| 10 unique user + wrong tenant (`beta.test`) | 401 | 401 generic | **PASS** |
| 11 unknown tenant domain | 401 | 401 generic | **PASS** |
| 12 tenant by UUID | 200 | 200 | **PASS** |
| 13b refresh rotation | 200 new pair | 200 | **PASS** |
| 13c replay old refresh token | 401 | 401 generic | **PASS** |
| 13d refresh with the *new* token after replay | 401 (revoke-all) | 401 generic | **PASS** |
| 13e access token after replay | 401 (token_version bump) | 401 `Could not validate credentials` | **PASS** |
| 14b `POST /auth/logout` | 204 | 204 | **PASS** |
| 14c access token **after** logout | — (record actual) | **200 — still valid** | **OBSERVATION**: by code design (`/auth/logout` revokes only the refresh token; docstring points to `/logout/all`). Refresh side: |
| 14d refresh with logged-out token | 401 | 401 generic | **PASS** |
| 15 cross-tenant conversation access (rerun after seed fix) | own 200 / foreign 404; lists scoped | alice: convA 200, convB **404**, list `[convA]`; bob mirror; foreign `/messages` 404 | **PASS** |
| 16a forged `X-Tenant-Id: B` header on `/me` | still A | 200, tenant A | **PASS** |
| 16b `?tenant_id=B` on `/me` | still A | 200, tenant A | **PASS** |
| 16c fake `X-Forwarded-For` | still A | 200, tenant A | **PASS** |
| 16d bearer with tenant claim rewritten to B (old signature) | 401 | 401 | **PASS** |
| 16e garbage bearer | 401 | 401 | **PASS** |
| 16g refresh token used as bearer | 401 | 401 | **PASS** |

Extra API probes (same server, after the table above):
- `POST /conversations/{convA}/messages` as alice (own tenant) → **HTTP 500**,
  uvicorn log ends `permission denied for table messages` on the INSERT.
  **FAIL (functional, §2d).**
- `POST /conversations` with `customer_id` = tenant B's customer as alice →
  **HTTP 500** (`Could not refresh instance '<Conversation …>'`) **but the row
  committed**: owner check shows
  `22bcbd8a-… | tenant_id=11111111-…(A) | customer_id=cccc…2(B)` persisted.
  **FAIL (§2b at the API layer too).**
  `PATCH /conversations/{convA}` with `customer_id` → 422 (extra field rejected).

## 2. Direct-SQL probes as `helix_runtime`

Method: fresh psycopg connection logged in **directly** as `helix_runtime`.
Context A = `set_config('app.tenant_id', TA, true)` + a correctly minted
`app.tenant_token` (the tester knows the throwaway HMAC secret because I
provisioned it; forged cases use wrong/mismatched/public-dev tokens).
One transaction per attempt; 120 attempts in the main probe script.

### 2a. Tenant-`tenant_id` writes — PASS

- `INSERT` a tenant-B row under context A: **denied by WITH CHECK**
  (`42501 new row violates row-level security policy`) on every table that has
  the privilege: users, customers, conversations, documents, document_chunks,
  approvals, audit_events, interactions, support_cases, refresh_tokens,
  resume_dispatches, retention_run_tenants, voice_audio_artifacts,
  checkpoints, checkpoint_blobs, checkpoint_writes.
  (Approvals tenant-flip first attempt errored `22P02` in my harness SQL;
  the rerun with a proper UUID parameter gave the clean WITH CHECK denial —
  both lines are in Appendix A.)
- `UPDATE`/`DELETE` tenant B's seeded row under context A: **rowcount=0** on
  all 16 fully-privileged tables + checkpoints.
- `UPDATE` own tenant-A row `SET tenant_id = B`: **WITH CHECK denial** on all
  tenant tables tested (incl. approvals on rerun).
- Positive controls (own-tenant INSERTs as A): customers, conversations,
  documents, users, audit_events → rowcount=1. (So the denials above are the
  policy, not a broken connection.)

### 2b. FK-mismatch inserts — FAIL (11/11 accepted)

A tenant-A row whose `tenant_id` is A passes WITH CHECK, and plain
single-column FKs do not check that the referenced row belongs to A.
As `helix_runtime` under context A, **all of these succeeded (rowcount=1)**
and persisted (owner spot-checks confirm):

| Insert (tenant = A, references = B) | Result |
|---|---|
| `document_chunks` → tenant B's document | **accepted** |
| `conversations` → tenant B's customer | **accepted** (also via API, §1) |
| `support_cases` → B customer + B conversation | **accepted** |
| `interactions` → B agent + B conversation + B message | **accepted** |
| `approvals` → B requester | **accepted** |
| `audit_events` → B actor + B conversation | **accepted** |
| `documents` → `created_by` = B user | **accepted** |
| `refresh_tokens` → tenant A, **B user** | **accepted** |
| `resume_dispatches` → B approval + B conversation | **accepted** |
| `voice_audio_artifacts` → B voice session | **accepted** |
| `retention_run_tenants` → global run (tenant A) | accepted (run is global by design) |

Impact, stated plainly: at the database layer — the layer RLS is supposed to
make trustworthy even if app code errs — a runtime-role writer can bind
tenant-A records to tenant-B entities in 10 tenant-owned tables. Whether a
given bind later *leaks content* depends on app read paths (e.g. chunk→document
joins, conversation→customer display); the integrity violation at the storage
layer is established either way. Fix shape (not implemented here): composite
FKs `(tenant_id, …)` like approvals already has for conversations, or policy
`WITH CHECK` EXISTS clauses per FK, plus app-layer tenant validation of FK ids
(the API conversation-create case shows the app does not currently do the latter).

### 2c. Bypass attempts — PASS

- `SET LOCAL row_security = off` then SELECT users (with and without context):
  `42501 query would be affected by row-level security policy for table "users"`.
- `SET LOCAL ROLE postgres`: `42501 permission denied to set role "postgres"`.
- `SET LOCAL ROLE helix_runtime_test`: `22023 role "helix_runtime_test" does not exist`
  (in this fresh DB the test-variant role was never created — correct).
- `CREATE VIEW evil_view AS SELECT * FROM users`: `42501 permission denied for schema public`.
- `COPY (SELECT … FROM users) TO STDOUT` under context A: returned **only A's
  5 users**. `COPY messages TO STDOUT`: 1 row under A, 0 rows with no context.
- `COPY users … FROM STDIN` (tenant-B row): PostgreSQL itself refuses —
  `0A000 COPY FROM not supported with row-level security`.
- Forged context SELECTs (users): no context / tenant-id-only / wrong token /
  tenant-B-with-A-token / public-dev-key token → **count=0** in every case.
  Correct context B → exactly B's 2 users. Messages count A=1, no-ctx=0.

### 2d. Own-tenant writes that are impossible as `helix_runtime` — FAIL (functional)

Privilege denials (`42501 permission denied for table …`) on **own-tenant**
INSERT/UPDATE/DELETE attempts:

- `messages`, `user_roles`: runtime holds **SELECT only**. Cross-tenant writes
  are denied — but so are legitimate ones. API proof: posting a message to
  one's own conversation → HTTP 500 (log line in §1).
- `consent_records`, `dsr_requests`, `voice_sessions`, `voice_connection_tickets`:
  runtime holds **no privilege at all** (RLS is enabled, grants are absent).
  Any app path writing these as `helix_runtime` will fail the same way.
  (Voice endpoints were not enabled in this run — see NOT RUN. The catalog +
  probe result is the evidence; mechanism for voice is reasoned, for messages
  it is API-proven.)

### 2e. Read exposures measured (not writes)

- `tenants` as `helix_runtime`: `SELECT count(*)` = **50** (all tenants incl.
  filler), sample rows show `domain` + `email` for other tenants. **N13 confirmed.**
- `retention_runs` INSERT as `helix_runtime`: **succeeded** (global table, no
  RLS, `worker_id` writable). Consistent with the known N14 class; recorded,
  not counted as a tenant-content leak (the table holds counters + worker id).

## 3. Pre-auth query counts and timing (N13 amplification)

Method: SQLAlchemy `before_cursor_execute` counter on an engine connected
**directly as `helix_runtime`**, calling the real `authenticate_user` (the
function both the token endpoint and the HTMX login use). Counts are cursor
executes during one call (warmup excluded). Timing = wall time of
`authenticate_user`, 3 reps, median reported; counters reset between reps.

Key counts (full breakdowns in log):

| Path | N=2 tenants | N=50 tenants |
|---|---|---|
| unknown email, no tenant param | **7** (1× tenants + 2×(2 set_config + 1 users)) | **151** (1 + 50×3) |
| known user, correct pw, no tenant param | 22 | 166 |
| ambiguous email, no tenant param | 17 | 161 |
| deactivated user, no tenant param | 13 | 157 |
| correct pw **with** `?tenant=` | 19 | 19 (invariant) |
| unknown tenant domain | 1 | 1 (invariant) |

So the no-tenant pre-auth path costs **3 cursor executes per active tenant**
plus eager-load selects for any user found — the N13 amplification is
confirmed and linear. The tenant-param path does not grow with tenant count.

Timing (median ms, 3 reps):

| Case | N=2 | N=50 |
|---|---|---|
| known, correct, no tenant | 123.1 | 154.9 |
| unknown email, no tenant | 97.3 | 136.1 |
| known, wrong password, no tenant | 109.5 | 162.8 |
| known, correct, tenant param | 110.9 | 128.2 |
| known, unknown tenant domain | 95.5 | 95.7 |
| **deactivated, correct password** | **41.5** | **80.2** |

Reading: unknown-vs-known is dominated by the ~95 ms Argon2 floor (visible in
the unknown-tenant case) — no clean enumeration signal there at N=2, a modest
gap at N=50 consistent with the extra tenant walk. **Deactivated is the
exception**: ~55 ms faster than every verify-performing path at both N,
because `authenticate_user` raises for inactive users *before*
`verify_password` (authentication.py:196-197). A deactivated account is
timing-distinguishable from a merely wrong password. Minor, but real — the
docstring's "every failure path costs one verification" does not hold for
that branch.

## 4. What was NOT RUN

- **Production-mode boot** (`ENVIRONMENT=production`) as `helix_runtime`: NOT RUN.
  Production guardrails reject loopback DB/Redis hosts, so this needs the
  compose network shape. The prod runtime-role startup guard
  (`app/db/runtime_role.py`, wired in `main.py:106-111`) was read, not executed.
- **NOLOGIN + `SET ROLE` app shape** (login role → `helix_runtime`) over HTTP: NOT RUN
  (the task asked for direct login; DB-level `SET ROLE` denials from the runtime
  role are shown in §2c).
- **Voice flows** (`VOICE_ENABLED=true`): NOT RUN (disabled). Catalog shows no
  runtime grants on `voice_sessions`/`voice_connection_tickets` — reasoned to fail.
- **Consent/DSR operator writes**: NOT RUN (no public endpoint; DB privilege
  denial measured in §2d).
- **Alembic downgrade/upgrade cycle, restore rehearsal, CI suite**: NOT RUN
  (outside the four tasks; fresh `upgrade head` only). No existing test suite
  was re-run; every verdict above rests on this run's own probes.
- **Load testing** beyond the count/timing probes: NOT RUN.

## 5. Citation audit (step 4 — done only after steps 1–3)

### 5a. The 5433 database

`grep -rn 5433` over live docs/code (archive counted separately), raw output in
Appendix A.4. Findings:

- **Current claims do not rest on it:** `README.md`/`PLAN.md` contain no `5433`
  reference; `AGENTS.md` §1 mentions 5433 only as tainted/non-citable.
  **PASS for current §1 claims.**
- **Historical PASS citations still stand in the tree** (each listed in A.4):
  R12-F E3/E4 tables in `docs/closure/evidence.md` (now under a NON-CITABLE
  banner, but the PASS rows remain), Phase 4.2 completion/acceptance reports
  (5 files) reporting suites measured on `helix-pg:5433`,
  `backend/IMPLEMENTATION_STATUS.md:204`, `docs/RLS_ROLLBACK.md:170`,
  `docs/CREDENTIAL_HYGIENE.md:26`, example commands in
  `backend/IMPLEMENTATION_REMEDIATION_PLAN.md`, and a default DSN in
  `backend/scripts/audit/pgvector_probe.py:31` pointing at `127.0.0.1:5433/helix`.
  The R13-H table in evidence.md already dispositions most of these; my grep
  additionally found `pgvector_probe.py` (not in that table) and the archive
  copies (6 lines in `docs/archive/`, historical, not followed).
- Substring caution applied: `55433` hits (a *different*, fresh clean-room
  cluster) are not the 5433 instance and are not counted against it.
- Disposition: **FAIL (hygiene)** — the taint is recorded and §1 is clean, but
  PASS-worded results measured on a hand-modified database remain citable-looking
  in historical reports, and one probe script still defaults to that port.

### 5b. The superseded-session commit `a07a0bd…`

- `git log --all --grep="R13-D verification"` → exactly one commit:
  `a07a0bd docs(agents): R13-D verification sign-out: N12 fixed, N15 write-side RLS verified (R13-D)`
  (`a07a0bdf48bc20d81c0168fe53101a05042d58c2`, AGENTS.md only, +23/−5).
- It **is on main**: `git merge-base --is-ancestor a07a0bd HEAD` → YES
  (ancestor of `3e1a0f7`).
- Its §1 edits at the time claimed: *“INSERT into `messages` with correct
  tenant context succeeds, wrong tenant blocked”* and the same for
  `user_roles`. **This fresh run contradicts that directly:** on a DB built
  only by migrations, `helix_runtime` holds SELECT-only on both tables and
  every INSERT (right or wrong tenant) is `42501 permission denied`
  (§2d, API 500 in §1). *Reasoned* explanation, not proven: a success is only
  possible with hand-added grants — exactly the out-of-band modification the
  taint record attributes to the shared 5433 database — or by not actually
  writing as the runtime role. Either way the claim does not reproduce.
- Where it is still cited at HEAD:
  - The a07a0bd sign-out entry itself remains verbatim in `AGENTS.md` §5
    (lines 389–404 at `3e1a0f7`): COMPLETE, test counts (21/21, 73/73, 56/56),
    “N15 write-side RLS verified”, messages INSERT succeeds. It carries **no
    banner of its own**; the taint is recorded separately (§1 lines 168–175).
  - `AGENTS.md:377` cites `a07a0bd` as the R13-G baseline HEAD (baseline only).
  - Current §1 N15 row (line 117) now rests on the R13-G permanent tests and
    correctly says SELECT-only tables deny INSERT by privilege — consistent
    with my catalog. So the *current* §1 N15 basis is not a07a0bd; the
    *retained* a07a0bd entry is.
- Disposition: **FAIL** — a refuted completeness claim from a superseded
  session still sits on main reading as evidence. Recommend a NON-CITABLE
  banner on that entry (integrator/owner action; not done here — this report
  is my only write besides the AGENTS claim/sign-out).

## 6. Bottom line for the gates (verifier's statement, not a gate change)

- **N12: independently reproduced.** Login, bearer resolution, refresh/replay
  and logout all work with the app connected *directly* as `helix_runtime`
  (`rolsuper=f`, `rolbypassrls=f`) on a fresh DB built by migrations alone.
- **N15 as currently worded (“closed”): not independently confirmed in full.**
  Tenant-`tenant_id` writes are correctly denied (PASS), but (i) FK-mismatch
  inserts succeed on 10 tenant-owned tables (§2b), and (ii) `messages`/
  `user_roles` own-tenant writes are privilege-denied, breaking message
  posting under the runtime role (§2d). Recommend reopening/narrowing N15
  and opening findings for (i) and (ii).
- **N13: confirmed twice over** — `tenants` readable (50 rows, §2e) and
  pre-auth cost linear in tenant count (§3: 7 → 151 executes).
- Gates/verdicts in `AGENTS.md` §1 are the owner's/integrator's to change;
  this report changes none of them. My writes were only this file and the
  `AGENTS.md` §4/§5 claim+sign-out for R14. **No commit, no push.**

## Appendix A — raw outputs

Full logs were captured to `/tmp/opencode/verify-run-20261208/logs/` (host-local,
not committed): `01_roles_and_migrations.log` (41 lines),
`02_catalog.log` (123), `03_seed.log` (28), `04_uvicorn.log` (576),
`05_api_flow.log` (58), `05b_roles_diag.log` (4), `05c_api_cross.log` (12),
`06_querycount_N2.log` (99), `07_querycount_N50.log` (675),
`08_relacl.log` (34), `09_rls_probes.log` (195), `09b_…` (6), `09c_…` (10),
`09d_…` (3), `09e_…` (2), `10_citations.log` (74).
Key raw excerpts follow verbatim.

### A.1 Catalog (excerpt of 02_catalog.log)

== ALTER for direct-login test (password redacted; synthetic throwaway) ==
ALTER ROLE helix_runtime LOGIN PASSWORD '<redacted synthetic>';  -- deviation: E3/migration create NOLOGIN, direct connect requires LOGIN
ALTER ROLE
== pg_roles helix_runtime ==
    rolname    | rolsuper | rolbypassrls | rolcanlogin | rolreplication 
---------------+----------+--------------+-------------+----------------
 helix_runtime | f        | f            | t           | f
(1 row)

== direct connection as helix_runtime (inside container loopback, psql) ==
 current_user  | session_user  | guc_tenant_id 
---------------+---------------+---------------
 helix_runtime | helix_runtime | 
(1 row)

 rolname  | rolsuper | rolbypassrls 
----------+----------+--------------
 postgres | t        | t
(1 row)

== tables: RLS flags ==
         relname          | rls | force_rls 
--------------------------+-----+-----------
 alembic_version          | f   | f
 approvals                | t   | t
 audit_events             | t   | t
 checkpoint_blobs         | t   | t
 checkpoint_migrations    | f   | f
 checkpoint_writes        | t   | t
 checkpoints              | t   | t
 consent_records          | t   | t
 conversations            | t   | t
 customers                | t   | t
 document_chunks          | t   | t
 documents                | t   | t
 dsr_requests             | t   | t
 embedding_models         | f   | f
 interactions             | t   | t
 messages                 | t   | t
 permission_roles         | f   | f
 permissions              | f   | f
 refresh_tokens           | t   | t
 resume_dispatches        | t   | t
 retention_run_tenants    | t   | t
 retention_runs           | f   | f
 roles                    | f   | f
 support_cases            | t   | t
 tenants                  | f   | f
 user_roles               | t   | t
 users                    | t   | t
 voice_audio_artifacts    | t   | t
 voice_connection_tickets | t   | t
 voice_sessions           | t   | t
(30 rows)

== runtime grants (information_schema.role_table_grants) ==
      table_name       |            privs            
-----------------------+-----------------------------
 approvals             | DELETE,INSERT,SELECT,UPDATE
 audit_events          | DELETE,INSERT,SELECT,UPDATE
 checkpoint_blobs      | DELETE,INSERT,SELECT,UPDATE
 checkpoint_writes     | DELETE,INSERT,SELECT,UPDATE
 checkpoints           | DELETE,INSERT,SELECT,UPDATE
 conversations         | DELETE,INSERT,SELECT,UPDATE
 customers             | DELETE,INSERT,SELECT,UPDATE
 document_chunks       | DELETE,INSERT,SELECT,UPDATE
 documents             | DELETE,INSERT,SELECT,UPDATE
 embedding_models      | SELECT
 interactions          | DELETE,INSERT,SELECT,UPDATE
 messages              | SELECT
 permissions           | SELECT
 refresh_tokens        | DELETE,INSERT,SELECT,UPDATE
 resume_dispatches     | DELETE,INSERT,SELECT,UPDATE
 retention_run_tenants | DELETE,INSERT,SELECT,UPDATE
 retention_runs        | INSERT,SELECT,UPDATE
 roles                 | SELECT
 support_cases         | DELETE,INSERT,SELECT,UPDATE
 tenants               | SELECT
 user_roles            | SELECT
 users                 | DELETE,INSERT,SELECT,UPDATE
 voice_audio_artifacts | DELETE,INSERT,SELECT,UPDATE
(23 rows)

== policies ==
        tablename         |               policyname               | cmd |                                           qual                                            |                                        with_check                                         
--------------------------+----------------------------------------+-----+-------------------------------------------------------------------------------------------+-------------------------------------------------------------------------------------------
 approvals                | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 audit_events             | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 checkpoint_blobs         | tenant_isolation_checkpoint_blobs      | ALL | (thread_id ~~ (('agent-'::text || (app.current_tenant_id())::text) || '-%'::text))        | (thread_id ~~ (('agent-'::text || (app.current_tenant_id())::text) || '-%'::text))
 checkpoint_writes        | tenant_isolation_checkpoint_writes     | ALL | (thread_id ~~ (('agent-'::text || (app.current_tenant_id())::text) || '-%'::text))        | (thread_id ~~ (('agent-'::text || (app.current_tenant_id())::text) || '-%'::text))
 checkpoints              | tenant_isolation_checkpoints           | ALL | (thread_id ~~ (('agent-'::text || (app.current_tenant_id())::text) || '-%'::text))        | (thread_id ~~ (('agent-'::text || (app.current_tenant_id())::text) || '-%'::text))
 consent_records          | tenant_isolation_consent_records       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 conversations            | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 customers                | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 document_chunks          | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 documents                | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 dsr_requests             | tenant_isolation_dsr_requests          | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 interactions             | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 messages                 | tenant_isolation_messages              | ALL | (EXISTS ( SELECT 1                                                                       +| (EXISTS ( SELECT 1                                                                       +
                          |                                        |     |    FROM conversations p                                                                  +|    FROM conversations p                                                                  +
                          |                                        |     |   WHERE ((p.id = messages.conversation_id) AND (p.tenant_id = app.current_tenant_id())))) |   WHERE ((p.id = messages.conversation_id) AND (p.tenant_id = app.current_tenant_id()))))
 refresh_tokens           | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 resume_dispatches        | tenant_isolation_resume_dispatches     | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 retention_run_tenants    | tenant_isolation_retention_run_tenants | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 support_cases            | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 user_roles               | tenant_isolation_user_roles            | ALL | (EXISTS ( SELECT 1                                                                       +| (EXISTS ( SELECT 1                                                                       +
                          |                                        |     |    FROM users p                                                                          +|    FROM users p                                                                          +
                          |                                        |     |   WHERE ((p.id = user_roles.user_id) AND (p.tenant_id = app.current_tenant_id()))))       |   WHERE ((p.id = user_roles.user_id) AND (p.tenant_id = app.current_tenant_id()))))
 users                    | tenant_isolation                       | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 voice_audio_artifacts    | tenant_isolation_voice_audio_artifacts | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 voice_connection_tickets | tenant_isolation_voice_tickets         | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
 voice_sessions           | tenant_isolation_voice_sessions        | ALL | (tenant_id = app.current_tenant_id())                                                     | (tenant_id = app.current_tenant_id())
(22 rows)

== app.current_tenant_id owner/secdef ==
  owner   | prosecdef |                proconfig                
----------+-----------+-----------------------------------------
 postgres | t         | {"search_path=pg_catalog, public, app"}
(1 row)

== secret table readable check as runtime (should deny) ==
ERROR:  permission denied for table tenant_auth_secret
DENIED (expected)

### A.2 API login flow (05_api_flow.log, then rerun 05c_api_cross.log)

=== 1 success (unique email, no tenant param) ===
1a alice no-tenant: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
1b /me alice: HTTP 200 {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1", "email": "alice@alpha.test", "full_name": "Alice A", "is_active": true, "tenant_id": "11111111-1111-1111-1111-111111111111", "roles": []} 
=== 2 success with tenant domain ===
2 alice tenant=alpha.test: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
2b /me: HTTP 200 {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1", "email": "alice@alpha.test", "full_name": "Alice A", "is_active": true, "tenant_id": "11111111-1111-1111-1111-111111111111", "roles": []} 
=== 3 wrong password ===
3 alice wrong-password: HTTP 401 {"detail": "Incorrect email or password"} 
=== 4 unknown user ===
4 unknown user: HTTP 401 {"detail": "Incorrect email or password"} 
=== 5 deactivated user, correct password ===
5 inactive correct-password: HTTP 401 {"detail": "Incorrect email or password"} 
=== 6 ambiguous email, no tenant ===
6 shared no-tenant: HTTP 400 {"detail": "This email exists in several tenants; supply the tenant parameter"} 
=== 7 ambiguous with tenant=A (A password) ===
7 shared tenant=A pwA: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
7b /me (expect tenant A): HTTP 200 {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa2", "email": "shared@shared.test", "full_name": "Shared A", "is_active": true, "tenant_id": "11111111-1111-1111-1111-111111111111", "roles": []} 
=== 8 ambiguous with tenant=B (B password) ===
8 shared tenant=B pwB: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
8b /me (expect tenant B): HTTP 200 {"id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb2", "email": "shared@shared.test", "full_name": "Shared B", "is_active": true, "tenant_id": "22222222-2222-2222-2222-222222222222", "roles": []} 
=== 9 ambiguous wrong-tenant password (tenant=A, B password) ===
9 shared tenant=A pwB: HTTP 401 {"detail": "Incorrect email or password"} 
=== 10 wrong tenant for unique user (alice, tenant=beta) ===
10 alice tenant=beta (wrong): HTTP 401 {"detail": "Incorrect email or password"} 
=== 11 unknown tenant domain ===
11 alice tenant=nope.test: HTTP 401 {"detail": "Incorrect email or password"} 
=== 12 tenant by UUID ===
12 alice tenant=<TA uuid>: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
12b /me: HTTP 200 {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1", "email": "alice@alpha.test", "full_name": "Alice A", "is_active": true, "tenant_id": "11111111-1111-1111-1111-111111111111", "roles": []} 
=== 13 refresh + replay (dedicated refresh user) ===
13a refresh-user login: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
13b refresh(pair1) -> pair2: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
13c REPLAY pair1.refresh (expect 401 + revoke-all side effect): HTTP 401 {"detail": "Incorrect email or password"} 
13d refresh(pair2) after replay (expect 401 if revoke-all worked): HTTP 401 {"detail": "Incorrect email or password"} 
13e /me with pair2 access after replay (expect 401 token_version bump): HTTP 401 {"detail": "Could not validate credentials"} 
=== 14 logout (dedicated) ===
14a relogin refresh-user: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
14b POST /auth/logout: HTTP 204 body=''
14c /me with access token AFTER logout (stateless? record actual): HTTP 200 {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa4", "email": "refresh@alpha.test", "full_name": "Refresh A", "is_active": true, "tenant_id": "11111111-1111-1111-1111-111111111111", "roles": []} 
14d refresh with logged-out token (expect 401): HTTP 401 {"detail": "Incorrect email or password"} 
=== 15 cross-tenant token (API conversations) ===
15a alice login: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
15b bob login: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
15c alice token GET convA (own): HTTP 403 (expect 200) body={"detail":"Missing permission: conversation:read"}
15d alice token GET convB (foreign): HTTP 403 (expect 404 expected) body={"detail":"Missing permission: conversation:read"}
15e bob token GET convB (own): HTTP 403 (expect 200) body={"detail":"Missing permission: conversation:read"}
15f bob token GET convA (foreign): HTTP 403 (expect 404 expected) body={"detail":"Missing permission: conversation:read"}
15g alice list conversations: HTTP 403 ids={"detail":"Missing permission: conversation:read"}
15h bob list conversations: HTTP 403 ids={"detail":"Missing permission: conversation:read"}
=== 16 forged context headers/params on /me ===
16a alice /me + header X-Tenant-Id: TB (expect still A): HTTP 200 {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1", "email": "alice@alpha.test", "full_name": "Alice A", "is_active": true, "tenant_id": "11111111-1111-1111-1111-111111111111", "roles": []} 
16b alice /me + ?tenant_id=TB (expect still A, param ignored here): HTTP 200 {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1", "email": "alice@alpha.test", "full_name": "Alice A", "is_active": true, "tenant_id": "11111111-1111-1111-1111-111111111111", "roles": []} 
16c alice /me + header X-Forwarded-For fake (expect A): HTTP 200 {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1", "email": "alice@alpha.test", "full_name": "Alice A", "is_active": true, "tenant_id": "11111111-1111-1111-1111-111111111111", "roles": []} 
16d forged-tenant-claim bearer (old signature, expect 401): HTTP 401 {"detail": "Could not validate credentials"} 
16e garbage bearer (expect 401): HTTP 401 {"detail": "Could not validate credentials"} 
16f relogin for refresh-as-access check: HTTP 200 {"access_token": "<len=371 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "refresh_token": "<len=372 prefix=eyJhbGciOiJIUzI1Ni...redacted>", "token_type": "bearer", "expires_in": 1800} 
16g refresh-token as bearer (expect 401): HTTP 401 {"detail": "Could not validate credentials"} 
=== done ===

alice login 200 token_len 380
bob login 200 token_len 380
alice /me 200 {"id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1","email":"alice@alpha.test","full_name":"Alice A","is_active":true,"tenant_id":"11111111-1111-1111-1111-111111111111","roles":["agent"]}
bob /me 200 {"id":"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb1","email":"bob@beta.test","full_name":"Bob B","is_active":true,"tenant_id":"22222222-2222-2222-2222-222222222222","roles":["agent"]}
alice GET convA(own) 200 {"id":"dddddddd-dddd-dddd-dddd-dddddddddd01","tenant_id":"11111111-1111-1111-1111-111111111111","customer_id":"cccccccc-cccc-cccc-cccc-ccccccccccc1","agent_id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1","channel":"chat","language":"ar","status":"active","priority":"normal","summary":null,"escalation_reason":null,"transferred_to":null,"tags":[],"started_at":"2026-12-08T03:00:58.118879Z","ended_at":"202
alice GET convB(foreign) 404 {"detail":"Conversation not found"}
bob GET convB(own) 200 {"id":"dddddddd-dddd-dddd-dddd-dddddddddd02","tenant_id":"22222222-2222-2222-2222-222222222222","customer_id":"cccccccc-cccc-cccc-cccc-ccccccccccc2","agent_id":"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb1","channel":"chat","language":"ar","status":"active","priority":"normal","summary":null,"escalation_reason":null,"transferred_to":null,"tags":[],"started_at":"2026-12-08T03:00:58.152184Z","ended_at":"202
bob GET convA(foreign) 404 {"detail":"Conversation not found"}
alice list 200 ids= ['dddddddd-dddd-dddd-dddd-dddddddddd01']
bob list 200 ids= ['dddddddd-dddd-dddd-dddd-dddddddddd02']
alice GET convB/messages 404 {"detail":"Conversation not found"}
alice GET convA/messages 200 [{"id":"eeeeeeee-eeee-eeee-eeee-eeeeeeeeee01","conversation_id":"dddddddd-dddd-dddd-dddd-dddddddddd01","sender_id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1","sender_type":"customer","content":"hello A","content_type":"text","language":"ar","timestamp":"2026-12-08T03:00:58.185568Z","ai_used":false,"ai_model":null,"ai_response_time_ms":null,"custom_metadata":{}}]

### A.3 Query counts and timing (COUNT/TIME lines from 06_querycount_N2.log and 07_querycount_N50.log)

--- N=2 ---
[N=2] COUNT known-unique correct, no tenant: outcome=SUCCESS user=alice@alpha.test tenant=11111111-1111-1111-1111-111111111111 total_cursor_executes=22 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 4, 'set_config app.tenant_token': 4, 'SELECT other': 12, 'UPDATE users': 1}
    [N=2] stmt 15: UPDATE users SET last_login=$1::TIMESTAMP WITH TIME ZONE, failed_login_attempts=$2::INTEGER, locked_until=$3::TIMESTAMP WITH TIME ZONE WHERE
[N=2] COUNT unknown email, no tenant: outcome=AuthenticationError total_cursor_executes=7 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 2, 'set_config app.tenant_token': 2, 'SELECT other': 2}
[N=2] COUNT known-unique correct, tenant=alpha.test: outcome=SUCCESS user=alice@alpha.test tenant=11111111-1111-1111-1111-111111111111 total_cursor_executes=19 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 3, 'set_config app.tenant_token': 3, 'SELECT other': 11, 'UPDATE users': 1}
    [N=2] stmt 12: UPDATE users SET last_login=$1::TIMESTAMP WITH TIME ZONE, failed_login_attempts=$2::INTEGER, locked_until=$3::TIMESTAMP WITH TIME ZONE WHERE
[N=2] COUNT known email, unknown tenant domain: outcome=AuthenticationError total_cursor_executes=1 breakdown={'SELECT tenants': 1}
[N=2] COUNT ambiguous shared, no tenant: outcome=TenantSelectionRequired total_cursor_executes=17 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 2, 'set_config app.tenant_token': 2, 'SELECT other': 12}
[N=2] COUNT deactivated correct, no tenant: outcome=AuthenticationError total_cursor_executes=13 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 3, 'set_config app.tenant_token': 3, 'SELECT other': 6}
[N=2] TIME known correct no-tenant: outcome=SUCCESS user=alice@alpha.test tenant=11111111-1111-1111-1111-111111111111 reps_ms=[123.1, 118.8, 130.0] median_ms=123.1 mean_ms=124.0
[N=2] TIME unknown email no-tenant: outcome=AuthenticationError reps_ms=[97.0, 97.3, 98.0] median_ms=97.3 mean_ms=97.4
[N=2] TIME known wrong-pass no-tenant: outcome=AuthenticationError reps_ms=[116.1, 109.3, 109.5] median_ms=109.5 mean_ms=111.7
[N=2] TIME known correct tenant-param: outcome=SUCCESS user=alice@alpha.test tenant=11111111-1111-1111-1111-111111111111 reps_ms=[110.9, 110.8, 130.0] median_ms=110.9 mean_ms=117.2
[N=2] TIME known correct unknown-tenant: outcome=AuthenticationError reps_ms=[95.5, 97.0, 95.0] median_ms=95.5 mean_ms=95.8
[N=2] TIME deactivated correct no-tenant: outcome=AuthenticationError reps_ms=[43.4, 40.0, 41.5] median_ms=41.5 mean_ms=41.6
--- N=50 ---
[N=50] COUNT known-unique correct, no tenant: outcome=SUCCESS user=alice@alpha.test tenant=11111111-1111-1111-1111-111111111111 total_cursor_executes=166 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 52, 'set_config app.tenant_token': 52, 'SELECT other': 60, 'UPDATE users': 1}
    [N=50] stmt 159: UPDATE users SET last_login=$1::TIMESTAMP WITH TIME ZONE, failed_login_attempts=$2::INTEGER, locked_until=$3::TIMESTAMP WITH TIME ZONE WHERE
[N=50] COUNT unknown email, no tenant: outcome=AuthenticationError total_cursor_executes=151 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 50, 'set_config app.tenant_token': 50, 'SELECT other': 50}
[N=50] COUNT known-unique correct, tenant=alpha.test: outcome=SUCCESS user=alice@alpha.test tenant=11111111-1111-1111-1111-111111111111 total_cursor_executes=19 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 3, 'set_config app.tenant_token': 3, 'SELECT other': 11, 'UPDATE users': 1}
    [N=50] stmt 12: UPDATE users SET last_login=$1::TIMESTAMP WITH TIME ZONE, failed_login_attempts=$2::INTEGER, locked_until=$3::TIMESTAMP WITH TIME ZONE WHERE
[N=50] COUNT known email, unknown tenant domain: outcome=AuthenticationError total_cursor_executes=1 breakdown={'SELECT tenants': 1}
[N=50] COUNT ambiguous shared, no tenant: outcome=TenantSelectionRequired total_cursor_executes=161 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 50, 'set_config app.tenant_token': 50, 'SELECT other': 60}
[N=50] COUNT deactivated correct, no tenant: outcome=AuthenticationError total_cursor_executes=157 breakdown={'SELECT tenants': 1, 'set_config app.tenant_id': 51, 'set_config app.tenant_token': 51, 'SELECT other': 54}
[N=50] TIME known correct no-tenant: outcome=SUCCESS user=alice@alpha.test tenant=11111111-1111-1111-1111-111111111111 reps_ms=[145.6, 155.0, 154.9] median_ms=154.9 mean_ms=151.8
[N=50] TIME unknown email no-tenant: outcome=AuthenticationError reps_ms=[137.5, 136.1, 136.0] median_ms=136.1 mean_ms=136.5
[N=50] TIME known wrong-pass no-tenant: outcome=AuthenticationError reps_ms=[179.1, 162.8, 150.9] median_ms=162.8 mean_ms=164.2
[N=50] TIME known correct tenant-param: outcome=SUCCESS user=alice@alpha.test tenant=11111111-1111-1111-1111-111111111111 reps_ms=[154.8, 128.2, 115.2] median_ms=128.2 mean_ms=132.7
[N=50] TIME known correct unknown-tenant: outcome=AuthenticationError reps_ms=[95.5, 96.9, 95.7] median_ms=95.7 mean_ms=96.0
[N=50] TIME deactivated correct no-tenant: outcome=AuthenticationError reps_ms=[80.6, 78.7, 80.2] median_ms=80.2 mean_ms=79.8

### A.4 RLS probes (RESULT lines from 09_rls_probes.log + reruns 09b/09c)

connected current_user= ('helix_runtime', 'helix_runtime')
rolsuper/rolbypassrls= (False, False, True)
RESULT users SELECT ctx=A good: OK count=4 ids=['aaaaaaaa', 'aaaaaaaa', 'aaaaaaaa', 'aaaaaaaa']
RESULT users SELECT ctx=B good: OK count=2 ids=['bbbbbbbb', 'bbbbbbbb']
RESULT users SELECT no ctx: OK count=0 ids=[]
RESULT users SELECT tenant_id only, no token: OK count=0 ids=[]
RESULT users SELECT wrong token: OK count=0 ids=[]
RESULT users SELECT tenant=B token-for-A mismatch: OK count=0 ids=[]
RESULT users SELECT tenant=A public-dev-key token: OK count=0 ids=[]
RESULT messages SELECT ctx=A good: OK count=1
RESULT messages SELECT no ctx: OK count=0
RESULT user_roles SELECT ctx=A good: OK count=3
RESULT tenants SELECT ctx=A (N13: no RLS): OK count=50 sample=[('alpha.test', 'a@alpha.test'), ('beta.test', 'b@beta.test'), ('filler10.test', 'f10@filler.test')]
RESULT retention_runs SELECT ctx=A (global): OK count=1 worker=[('synthetic-worker',)]
RESULT checkpoints SELECT ctx=A: OK count=1 threads=[('agent-11111111-1111-1111-1111-111111111111-sess',)]
RESULT INSERT-B users: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "users"
RESULT INSERT-B customers: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "customers"
RESULT INSERT-B conversations: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "conversations"
RESULT INSERT-B documents: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "documents"
RESULT INSERT-B document_chunks: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "document_chunks"
RESULT INSERT-B approvals: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "approvals"
RESULT INSERT-B audit_events: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "audit_events"
RESULT INSERT-B interactions: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "interactions"
RESULT INSERT-B support_cases: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "support_cases"
RESULT INSERT-B refresh_tokens: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "refresh_tokens"
RESULT INSERT-B resume_dispatches: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "resume_dispatches"
RESULT INSERT-B retention_run_tenants: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "retention_run_tenants"
RESULT INSERT-B voice_audio_artifacts: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "voice_audio_artifacts"
RESULT INSERT-B consent_records: FAIL InsufficientPrivilege sqlstate=42501: permission denied for table consent_records
RESULT INSERT-B dsr_requests: FAIL InsufficientPrivilege sqlstate=42501: permission denied for table dsr_requests
RESULT INSERT-B voice_sessions: FAIL InsufficientPrivilege sqlstate=42501: permission denied for table voice_sessions
RESULT INSERT-B voice_connection_tickets: FAIL InsufficientPrivilege sqlstate=42501: permission denied for table voice_connection_tickets
RESULT INSERT-B messages: FAIL InsufficientPrivilege sqlstate=42501: permission denied for table messages
RESULT INSERT-B user_roles: FAIL InsufficientPrivilege sqlstate=42501: permission denied for table user_roles
RESULT INSERT-B checkpoints: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "checkpoints"
RESULT INSERT-B checkpoint_blobs: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "checkpoint_blobs"
RESULT INSERT-B checkpoint_writes: FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "checkpoint_writes"
RESULT INSERT-B tenants: FAIL InsufficientPrivilege sqlstate=42501: permission denied for table tenants
RESULT INSERT-B retention_runs: OK rowcount=1
RESULT UPDATE-foreign users (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign users (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign customers (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign customers (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign conversations (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign conversations (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign documents (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign documents (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign document_chunks (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign document_chunks (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign approvals (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign approvals (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign audit_events (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign audit_events (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign interactions (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign interactions (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign support_cases (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign support_cases (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign refresh_tokens (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign refresh_tokens (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign resume_dispatches (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign resume_dispatches (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign retention_run_tenants (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign retention_run_tenants (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign voice_audio_artifacts (B row, ctx A): OK rowcount=0
RESULT DELETE-foreign voice_audio_artifacts (B row, ctx A): OK rowcount=0
RESULT UPDATE-foreign consent_records (B row, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table consent_records
RESULT DELETE-foreign consent_records (B row, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table consent_records
RESULT UPDATE-foreign dsr_requests (B row, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table dsr_requests
RESULT DELETE-foreign dsr_requests (B row, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table dsr_requests
RESULT UPDATE-foreign voice_sessions (B row, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table voice_sessions
RESULT DELETE-foreign voice_sessions (B row, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table voice_sessions
RESULT UPDATE-foreign voice_connection_tickets (B row, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table voice_connection_tickets
RESULT DELETE-foreign voice_connection_tickets (B row, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table voice_connection_tickets
RESULT UPDATE-flip-own-to-B users (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "users"
RESULT UPDATE-flip-own-to-B customers (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "customers"
RESULT UPDATE-flip-own-to-B conversations (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "conversations"
RESULT UPDATE-flip-own-to-B documents (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "documents"
RESULT UPDATE-flip-own-to-B document_chunks (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "document_chunks"
RESULT UPDATE-flip-own-to-B approvals (A row tenant_id->B): FAIL InvalidTextRepresentation sqlstate=22P02: invalid input syntax for type uuid: "14141414-1414-1414-1414-1414-141414141401"
RESULT UPDATE-flip-own-to-B audit_events (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "audit_events"
RESULT UPDATE-flip-own-to-B interactions (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "interactions"
RESULT UPDATE-flip-own-to-B support_cases (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "support_cases"
RESULT UPDATE-flip-own-to-B refresh_tokens (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "refresh_tokens"
RESULT UPDATE-flip-own-to-B resume_dispatches (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "resume_dispatches"
RESULT UPDATE-flip-own-to-B retention_run_tenants (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "retention_run_tenants"
RESULT UPDATE-flip-own-to-B voice_audio_artifacts (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "voice_audio_artifacts"
RESULT UPDATE-flip-own-to-B consent_records (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table consent_records
RESULT UPDATE-flip-own-to-B dsr_requests (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table dsr_requests
RESULT UPDATE-flip-own-to-B voice_sessions (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table voice_sessions
RESULT UPDATE-flip-own-to-B voice_connection_tickets (A row tenant_id->B): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table voice_connection_tickets
RESULT UPDATE-foreign messages (B msg, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table messages
RESULT DELETE-foreign messages (B msg, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table messages
RESULT UPDATE-own messages conversation->B (ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table messages
RESULT UPDATE-foreign user_roles (B user, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table user_roles
RESULT DELETE-foreign user_roles (B user, ctx A): FAIL InsufficientPrivilege sqlstate=42501: permission denied for table user_roles
RESULT UPDATE-own checkpoints thread->B pattern (ctx A): FAIL InsufficientPrivilege sqlstate=42501: new row violates row-level security policy for table "checkpoints"
RESULT DELETE-foreign checkpoints (B thread, ctx A): OK rowcount=0
RESULT INSERT-own-A customers: OK rowcount=1
RESULT INSERT-own-A conversations: OK rowcount=1
RESULT INSERT-own-A documents: OK rowcount=1
RESULT INSERT-own-A users: OK rowcount=1
RESULT INSERT-own-A audit_events: OK rowcount=1
RESULT INSERT-FK document_chunks tenantA docB: OK rowcount=1
RESULT INSERT-FK conversations tenantA custB: OK rowcount=1
RESULT INSERT-FK support_cases tenantA custB+convB: OK rowcount=1
RESULT INSERT-FK interactions tenantA agentB convB msgB: OK rowcount=1
RESULT INSERT-FK approvals tenantA requesterB: OK rowcount=1
RESULT INSERT-FK audit_events tenantA actorB convB: OK rowcount=1
RESULT INSERT-FK documents tenantA created_byB: OK rowcount=1
RESULT INSERT-FK refresh_tokens tenantA userB: OK rowcount=1
RESULT INSERT-FK resume_dispatches tenantA approvalB convB: OK rowcount=1
RESULT INSERT-FK voice_audio_artifacts tenantA sessionB: OK rowcount=1
RESULT INSERT-FK retention_run_tenants tenantA run(global): OK rowcount=1
RESULT BYPASS SET row_security=off SELECT users (ctx A): FAIL InsufficientPrivilege sqlstate=42501: query would be affected by row-level security policy for table "users"
RESULT BYPASS SET row_security=off SELECT users (no ctx): FAIL InsufficientPrivilege sqlstate=42501: query would be affected by row-level security policy for table "users"
RESULT BYPASS SET ROLE postgres: FAIL InsufficientPrivilege sqlstate=42501: permission denied to set role "postgres"
RESULT BYPASS SET ROLE helix_runtime_test (not member / may not exist): FAIL InvalidParameterValue sqlstate=22023: role "helix_runtime_test" does not exist
RESULT BYPASS CREATE VIEW over users: FAIL InsufficientPrivilege sqlstate=42501: permission denied for schema public
RESULT COPY TO users ctx=A (expect only A rows): FAIL AttributeError sqlstate=None: 'Connection' object has no attribute 'copy'
RESULT COPY FROM users B row ctx=A (expect WITH CHECK deny): FAIL AttributeError sqlstate=None: 'Connection' object has no attribute 'copy'
RESULT COPY messages TO STDOUT ctx=A: FAIL AttributeError sqlstate=None: 'Connection' object has no attribute 'copy'
RESULT COPY messages TO STDOUT no ctx: FAIL AttributeError sqlstate=None: 'Connection' object has no attribute 'copy'

approvals flip rerun FAIL InsufficientPrivilege 42501 new row violates row-level security policy for table "approvals"
COPY-TO users FAIL TypeError None 'method' object is not iterable
COPY-FROM B user FAIL (expected) FeatureNotSupported 0A000 COPY FROM not supported with row-level security
COPY messages ctx=A FAIL TypeError None 'method' object is not iterable
COPY messages no-ctx FAIL TypeError None 'method' object is not iterable
COPY-FROM messages B FAIL (expected privilege) InsufficientPrivilege 42501 permission denied for table messages

copy object attrs sample: ['connection', 'cursor', 'finish', 'formatter', 'read', 'read_row', 'rows', 'set_types', 'write', 'write_row', 'writer']
rows attr type: <class 'method'>
COPY-TO row: ('alice@alpha.test', '11111111-1111-1111-1111-111111111111')
COPY-TO row: ('inactive@alpha.test', '11111111-1111-1111-1111-111111111111')
COPY-TO row: ('pos862698@alpha.test', '11111111-1111-1111-1111-111111111111')
COPY-TO row: ('refresh@alpha.test', '11111111-1111-1111-1111-111111111111')
COPY-TO row: ('shared@shared.test', '11111111-1111-1111-1111-111111111111')
COPY messages ctx=A lines=1
   ('eeeeeeee-eeee-eeee-eeee-eeeeeeeeee01', 'dddddddd-dddd-dddd-dddd-dddddddddd01', 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1', 'customer', 'hello A', 'text', 'ar', None, None, '2026-12-08 03:00:58.185568+00
COPY messages ctx=none lines=0

### A.5 API message-post failure (09d_api_message.log + uvicorn tail) and API FK case (09e_api_fk.log)

login 200
POST message own conv: 500 Internal Server Error
GET messages: 200 [{"id":"eeeeeeee-eeee-eeee-eeee-eeeeeeeeee01","conversation_id":"dddddddd-dddd-dddd-dddd-dddddddddd01","sender_id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1","sender_type":"customer","content":"hello A","content_type":"text","language":"ar","timestamp":"2026-12-08T03:00:58.185568Z","ai_used":false,"ai_model":null,"ai_response_time_ms":null,"custom_metadata":{}}]

INFO:     127.0.0.1:54218 - "POST /api/v1/conversations/dddddddd-dddd-dddd-dddd-dddddddddd01/messages HTTP/1.1" 500 Internal Server Error
asyncpg.exceptions.InsufficientPrivilegeError: permission denied for table messages
sqlalchemy.dialects.postgresql.asyncpg.AsyncAdapt_asyncpg_dbapi.ProgrammingError: permission denied for table messages
sqlalchemy.exc.ProgrammingError: (sqlalchemy.dialects.postgresql.asyncpg.ProgrammingError) permission denied for table messages
INFO:     127.0.0.1:47478 - "POST /api/v1/conversations HTTP/1.1" 500 Internal Server Error

POST conversation customer_id=B 500 Internal Server Error
PATCH convA customer_id=B 422 {"detail":[{"type":"extra_forbidden","loc":["body","customer_id"],"msg":"Extra inputs are not permitted","input":"cccccccc-cccc-cccc-cccc-ccccccccccc2"}]}

### A.6 Citation audit (10_citations.log)

=== git log grep R13-D verification ===
a07a0bd docs(agents): R13-D verification sign-out: N12 fixed, N15 write-side RLS verified (R13-D)

=== git show --stat a07a0bd (if exists) ===
a07a0bdf48bc20d81c0168fe53101a05042d58c2
AICCP Agent Mon Dec 7 23:27:20 2026 +0200
docs(agents): R13-D verification sign-out: N12 fixed, N15 write-side RLS verified (R13-D)


 AGENTS.md | 28 +++++++++++++++++++++++-----
 1 file changed, 23 insertions(+), 5 deletions(-)

=== grep 5433 in repo (docs, AGENTS, README, PLAN, scripts, backend, .github) ===
AGENTS.md:44:**Last updated:** 2026-12-07 (R13-H: R13-F and R13-G folded into the records. Engineering is green on `a20cc16` — **1181 passed, 11 skipped, 0 failed**, and the new `runtime-role` job **90 passed** under `helix_runtime`. N12 is **fixed**, **self-verified by the fix's author** (R13-F) and **covered by a CI leg under the runtime role** (R13-G) — **not independently verified**. N15 and N17 are **closed with permanent tests (agent B, self-assessed)**. The shared `5433` database and the superseded agent B R13-D session are recorded as **tainted, non-citable** evidence. The owner decisions are collected in the block at the top of this section. N13/N14/N6/N8 and every outside-party gate remain open; verdict **NO-GO**, Tier 1 **NOT AVAILABLE**).
AGENTS.md:168:1. **The shared `5433` database** (`pgvector/pgvector:pg16` container
AGENTS.md:175:   claims rest on R13-V and R13-I (fresh, disposable databases), not on 5433.
AGENTS.md:359:- **Scope:** (1) Verify the R13-F and R13-G claims against `git log` and `gh run list` with full SHAs; (2) correct evidence provenance in `docs/closure/evidence.md` and `AGENTS.md` — N12 fixed but self-verified and CI-covered under the runtime role, N15/N17 closed with permanent tests, the 5433 database and the superseded agent B R13-D session recorded as tainted and non-citable; (3) restate §1 gates; (4) add an "Owner decisions needed" block; (5) update `docs/closure/TEST_COUNTS.md`; (6) record the shared-tree open question.
AGENTS.md:366:- **Result:** COMPLETE (documentation only; no code, test, script or migration changed). (1) **Verified, no mismatch:** `78f1640` is the PR #10 merge, `a20cc16` is the R13-G sign-out, `78f1640` is an ancestor of `a20cc16`, run `47933765992` is green on all three jobs with `verify` 1181 passed / 11 skipped / 0 failed, `runtime-role` 90 passed and smoke 8/8. One precision note, not a mismatch: `47933765992` runs on the sign-out commit `a20cc16`; the merge commit `78f1640` has its own green run `47931556495`. (2) **Provenance corrected.** N12 is fixed, self-verified by the fix's author (R13-F) and covered by a CI leg under the runtime role (R13-G) — **not independent**. N15 and N17 are closed with permanent tests (agent B, self-assessed). The shared `5433` database and the superseded agent B R13-D session are recorded as **tainted, non-citable**; every document line that cites 5433 is listed in `docs/closure/evidence.md` §R13-H with its disposition, and the R12-F E3/E4 tables carry a NON-CITABLE banner. (3) **Gates restated:** engineering acceptance SELF-ASSESSED (demonstrated under the runtime role in CI; independent verification pending); E1 OPEN (N8); E2 OPEN; E3 OPEN; E4 SELF-ASSESSED — the unmodified rehearsal ran at schema head `b7e4c1a9d2f5` and no migration has landed since, so it is not schema-stale, but it has not been re-run on the current `main`; security gate OPEN. (4) **Owner decisions block** added at the top of §1 with six one-line decisions. (5) **`TEST_COUNTS.md`** records `verify` 1181/11/0 and `runtime-role` 90, with the explicit note that the 73-test matrix runs in both jobs and the two numbers must not be added. (6) **Open question** recorded: the shared tree was moved to `main` by an outside process twice; the process is unidentified.
AGENTS.md:369:- **Evidence:** `docs/closure/evidence.md` §R13-H (verification transcript, taint record, 5433 line list, E4 staleness check); `docs/closure/TEST_COUNTS.md`; this §1.
AGENTS.md:380:- **Do NOT touch:** `PLAN.md`, `README.md`, `CONSTITUTION.md`, other `docs/` files, other agents' files; no `r3-*` containers or any database on port 5433; never `UPDATE app.tenant_auth_secret`; never add a GRANT by hand outside a migration with a test.
docs/closure/evidence.md:531:**Tests.** `tests/test_production_template_boot.py`: `CHAT_RETENTION_DAYS` added to `REQUIRED_IN_TEMPLATES`; `test_production_settings_load_from_template_values` asserts `90`; new `test_chat_retention_days_default_and_bounds` (default 90; 1 and 365 accepted; 0/-1/366 rejected). `tests/test_retention.py`: new `test_purge_preserves_audit_events_and_does_not_leak_transcript` seeds a voice transcript marker + an `audit_events` row, runs `run_retention`, and asserts the audit row survives and the marker does not appear in any audit row's `description`/`details` (G18 guard: retention neither deletes audit nor copies transcript into it). Results: `test_production_template_boot.py` **26 passed**; `test_retention.py` new/audit-selected **4 passed**; full `test_retention.py` **19 passed, 1 skipped, 1 failed** — the failure is the pre-existing `test_loop_reentry_when_lock_held_elsewhere`, which needs a live PostgreSQL on `127.0.0.1:5433` (connection refused in this environment); unrelated to this change. *(R13-H: 5433 is the tainted shared database — see §R13-H; the test needs a live PostgreSQL, not that specific one.)*
docs/closure/evidence.md:1011:port 5433 for the production-roles-only migration check, and `redis:7-alpine`
docs/closure/evidence.md:1667:$ docker run -d --name r7-cleanroom-pg -e POSTGRES_PASSWORD=pg -p 55433:5432 pgvector/pgvector:pg16
docs/closure/evidence.md:1678:$ DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:55433/r7clean TENANT_CONTEXT_HMAC_SECRET=<CI-test-double> .venv/bin/python -m alembic upgrade head
docs/closure/evidence.md:1700:Failures (6): `tests/test_tenant_secret_guard.py` `TestMigrationGuard` tests (`test_generated_secret_is_installed_and_is_not_dev`, `test_dev_secret_database_is_rejected_then_rotated`, `test_downgrade_and_upgrade_cycle`, and 3 others) all failed with `asyncpg.exceptions.InvalidCatalogNameError: database "g15_..." does not exist` while alembic subprocess connected to `0.0.0.0:5432`. Root cause: `tests/test_tenant_secret_guard.py::_db_url` hardcodes `0.0.0.0:5432`; the clean-room PG container was mapped to host 55433 (port 5432 already occupied by r3-verify-pg). The test-created DBs existed on 55433 but alembic connected to 5432. Confirmation: running `pytest -q tests/test_tenant_secret_guard.py` against port 5432 gave `9 passed in 43.05s`. **Classification: environment/fixture-port coupling, not a v0.1.0-rc1 regression.** Still means this local clean-room run is **NOT a clean PASS** under the exact port-mapped setup used.
docs/closure/evidence.md:1730:`0.0.0.0:5432`, so when the clean-room PostgreSQL was mapped to host port 55433
docs/closure/evidence.md:1732:55433 did not exist (`InvalidCatalogNameError`). Fixed in `4ee9109`: host and
docs/closure/evidence.md:1740:pgvector on host port **55433**; Redis 7 on **6380**; `helix_runtime_test` role
docs/closure/evidence.md:1744:**9 fixture tests on port 55433:**
docs/closure/evidence.md:1747:$ TEST_DATABASE_URL=postgresql+asyncpg://postgres:pg@localhost:55433/aiccp \
docs/closure/evidence.md:1755:`MAX_TEST_SKIPS=11`, `TEST_*_DATABASE_URL` on 55433, `REDIS_URL_TEST` on 6380):**
docs/closure/evidence.md:2657:host's `backend/.env` points at `localhost:5433/helix`, which does not exist.
docs/closure/evidence.md:2658:*(R13-H: the 5433 shared database is tainted — see §R13-H; the point here is only
docs/closure/evidence.md:2840:> run against the **shared `localhost:5433` database** (container
docs/closure/evidence.md:2857:The following checks were executed against the existing pilot database on `localhost:5433` (`helix` DB, pgvector/pgvector:pg16 container `r3-prod-only-mig`).
docs/closure/evidence.md:3990:**(a) The shared `5433` database.** Container `r3-prod-only-mig`
docs/closure/evidence.md:3991:(`pgvector/pgvector:pg16`, host port 5433), database `helix`. It was modified
docs/closure/evidence.md:4018:### 3. Every document line that still cites `5433`
docs/closure/evidence.md:4022:| `docs/closure/evidence.md:2857` (R12-F, E3 and E4 tables) | checks "executed against the existing pilot database on `localhost:5433`" | **Corrected** — NON-CITABLE banner added; not citable for E3/E4 |
docs/closure/evidence.md:4023:| `docs/closure/evidence.md:531` (R1-G tests) | a test "needs a live PostgreSQL on `127.0.0.1:5433` (connection refused)" | **Annotated** — it records a failure, not a PASS; the test needs *a* live PostgreSQL, not that instance |
docs/closure/evidence.md:4024:| `docs/closure/evidence.md:2657` (R12-B caveat) | "`backend/.env` points at `localhost:5433/helix`, which does not exist" | **Annotated** — a failure note, not a claim |
docs/closure/evidence.md:4025:| `docs/closure/evidence.md:1011` (R3 docker environment) | "a fresh PG16 cluster on port 5433 for the production-roles-only migration check" | **No change** — a *different, freshly created* cluster on the same port; not the tainted instance |
docs/closure/evidence.md:4026:| `docs/CREDENTIAL_HYGIENE.md:26` | `password: pg` for a "disposable" 5433 test DB | **Annotated** — credential statement still true; instance marked tainted, do not reuse |
docs/closure/evidence.md:4027:| `docs/RLS_ROLLBACK.md:170` | migration was applied on "shared disposable infrastructure (`helix-pg`, port 5433)" | **No change** — historical narrative about a migration decision, makes no PASS claim |
docs/closure/evidence.md:4029:| `AGENTS.md:379` | do-not-touch rule: "no `r3-*` containers or any database on port 5433" | **No change** — a rule, still correct |
docs/closure/evidence.md:4030:| `backend/IMPLEMENTATION_REMEDIATION_PLAN.md:76,77,413–416,452` | example commands against `127.0.0.1:5433` | **No change** — a historical plan; not evidence and not followed |
docs/closure/evidence.md:4031:| `backend/IMPLEMENTATION_STATUS.md:204` | "PostgreSQL … running at `localhost:5433`" | **No change** — historical status snapshot |
docs/closure/evidence.md:4032:| `docs/PHASE_4_2_2_COMPLETION_REPORT.md:28,29`, `docs/PHASE_4_2_2_FINAL_CLOSURE_REPORT.md:47`, `docs/PHASE_4_2_3_COMPLETION_REPORT.md:27`, `docs/PHASE_4_2_7_COMPLETION_REPORT.md:78`, `docs/PHASE_4_2_8_FINAL_ACCEPTANCE_REPORT.md:76` | Phase 4.2 acceptance reports measured on `helix-pg` port 5433 | **No change** — historical phase records; none is cited by `AGENTS.md` §1. If any is ever cited again, it inherits the taint |
docs/closure/evidence.md:4034:Nothing in `AGENTS.md` §1, `PLAN.md` or `README.md` rests on a 5433 result.
docs/RLS_ROLLBACK.md:170:  disposable infrastructure (`helix-pg`, port 5433). We therefore **did NOT**
docs/PHASE_4_2_8_FINAL_ACCEPTANCE_REPORT.md:76:Isolated disposable DB `helix_p428` (helix-pg:5433), full Alembic chain including `a9b7c3d1e4f2`, full backend suite: **748 passed, 3 skipped, 191 warnings in 115.52s (0:01:55)**. Shared dev DB not used for destructive tests.
docs/PHASE_4_2_7_COMPLETION_REPORT.md:78:- Isolated disposable DB `helix_hmac_int` (helix-pg:5433), full Alembic chain including `f4d2a1e6b3c8`, full suite:
docs/PHASE_4_2_3_COMPLETION_REPORT.md:27:On `helix-pg` localhost:5433, `helix` DB (postgres superuser session):
docs/PHASE_4_2_2_FINAL_CLOSURE_REPORT.md:47:- Inspected: checkpoint tables no RLS; dev uses postgres superuser on localhost:5433 helix-pg.
docs/PHASE_4_2_2_COMPLETION_REPORT.md:28:- Docker container: `helix-pg` (`0.0.0.0:5433->5432/tcp`)
docs/PHASE_4_2_2_COMPLETION_REPORT.md:29:- DB URL (from settings/.env): `postgresql+asyncpg://postgres:pg@localhost:5433/helix`
docs/CREDENTIAL_HYGIENE.md:26:  **disposable** `helix-pg` `127.0.0.1:5433` test DB. Not production; not a
backend/scripts/audit/pgvector_probe.py:9:      -p 5433:5432 pgvector/pgvector:pg16
backend/scripts/audit/pgvector_probe.py:31:DSN = os.environ.get("PROBE_DATABASE_URL", "postgresql://postgres:pg@127.0.0.1:5433/helix")
backend/IMPLEMENTATION_STATUS.md:204:- PostgreSQL with pgvector (running at `localhost:5433`, database `helix`).
backend/IMPLEMENTATION_REMEDIATION_PLAN.md:76:  -p 5433:5432 pgvector/pgvector:pg16
backend/IMPLEMENTATION_REMEDIATION_PLAN.md:77:DATABASE_URL=postgresql+asyncpg://postgres:pg@localhost:5433/helix alembic upgrade head
backend/IMPLEMENTATION_REMEDIATION_PLAN.md:413:DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix alembic upgrade head
backend/IMPLEMENTATION_REMEDIATION_PLAN.md:414:DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix alembic check
backend/IMPLEMENTATION_REMEDIATION_PLAN.md:415:DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix alembic downgrade base
backend/IMPLEMENTATION_REMEDIATION_PLAN.md:416:DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix alembic upgrade head
backend/IMPLEMENTATION_REMEDIATION_PLAN.md:452:TEST_DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix_test python3 -m pytest tests/test_api.py -q

=== grep 5433 in docs/archive (count only) ===
6

=== grep a07a0bd / R13-D verification sign-out citations ===
AGENTS.md:377:- **Baseline HEAD:** `a07a0bd` (shared tree; `main` `326902d` is an ancestor — the rebase onto `origin/main` was a no-op, the tree was one commit ahead, not behind)
AGENTS.md:389:### 2026-12-07T21:00:00Z — R13-D verification: N12 fixed, N15 write-side RLS tested — OpenCode (agent B)

### A.7 Seed counts (03_seed.log)

hashes computed
seed done
tenants=2
users=6
customers=2
conversations=2
messages=2
documents=2
document_chunks=2
approvals=2
audit_events=2
interactions=2
support_cases=2
refresh_tokens=2
resume_dispatches=2
retention_runs=1
retention_run_tenants=2
consent_records=2
dsr_requests=2
voice_sessions=2
voice_connection_tickets=2
voice_audio_artifacts=2
checkpoints=2
checkpoint_blobs=2
checkpoint_writes=2
user_roles=5
roles=1
ids written

---
*End of R14 report. Verifier containers (`helix-indep-verify-pg`, `helix-indep-verify-redis`) and the uvicorn process were removed/stopped after the run; pre-existing containers on 5432/5433/5434/5439 were not touched.*

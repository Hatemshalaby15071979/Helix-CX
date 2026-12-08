# R14-B report — application under `helix_runtime` (agent B)

**Stage:** R14-B (branch `agent/B/r14b`, PR #11). **Baseline:** `df19a3f`
(main, R14-C sign-out). Prior sign-offs (a07a0bd, R13-G) were **not** trusted;
every claim below was reproduced first on a fresh migration-built database.

**Findings status:** N15 reopened remains open until independent
re-verification. N18, N19, N20 are reported **FIXED, awaiting independent
re-verification** — agent B does not close findings. N8 (downloads) and N13
(owner decision) were not touched and stay held.

---

## STEP 1 — Reproduction (before any fix)

Own containers only (`r14b-pg` pgvector/pg16 on 5451, `r14b-redis` on 6391),
roles created by the E3 runbook's literal SQL
(`CREATE ROLE helix_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS NOREPLICATION`)
plus `LOGIN` for the direct-connect reproduction, `alembic upgrade head` to
`b7e4c1a9d2f5` on an empty DB, app (uvicorn, fresh code) connected directly
as `helix_runtime`. Full logs in the run directory
(`/tmp/opencode/r14b-run/logs/` on the dev host).

### 1a. Post a message → HTTP 500

```
login alice: 200
STEP1a POST /conversations/{convA}/messages: 500 Internal Server Error
asyncpg.exceptions.InsufficientPrivilegeError: permission denied for table messages
```

### 1b. Privilege inventory (before)

Grants measured from `pg_class.relacl`; app writes from models + services
(grep evidence in the run log). `helix_runtime` grants before R14-B:

| Table | App writes (evidence) | Grants before | Gap |
|---|---|---|---|
| tenants | none found (operator provisioning; app reads for resolution) | SELECT | — read-only by design (allow-list) |
| users | UPDATE counters/version/last_login (authentication, auth api) | arwd | none |
| user_roles | role assignment rows (admin/tooling ORM writes) | **SELECT only** | **no INSERT/UPDATE/DELETE** |
| roles | none (seeded); reads for names | SELECT | — read-only by design |
| permissions | none (matrix in code) | SELECT | — read-only by design |
| permission_roles | none (fixtures/migrations only) | **none** | — read-only by design |
| refresh_tokens | INSERT/UPDATE rotation+revoke (auth api) | arwd | none |
| customers | INSERT/UPDATE/DELETE (services/api) | arwd | none |
| conversations | INSERT/UPDATE/DELETE (services, retention) | arwd | none |
| messages | INSERT (add_message/answers/voice), UPDATE (transcription), DELETE (retention) | **SELECT only** | **all writes denied → 1a** |
| documents | INSERT/UPDATE/DELETE (ingestion, knowledge api) | arwd | none |
| document_chunks | INSERT/DELETE (ingestion) | arwd | none |
| approvals | INSERT/UPDATE (request/decide/scrub) | arwd | none |
| audit_events | INSERT (record_event), UPDATE (scrub) | arwd | none |
| interactions | INSERT/UPDATE (tools/approvals/retention) | arwd | none |
| support_cases | INSERT/UPDATE (tools/retention) | arwd | none |
| consent_records | INSERT/UPDATE (dsr.record_consent) | **none** | **all denied** |
| dsr_requests | INSERT (dsr ledger) + SELECT back | **none** | **all denied** |
| voice_sessions | INSERT/UPDATE transitions, DELETE (retention) | **none** | **all denied** |
| voice_connection_tickets | INSERT, UPDATE consume/revoke | **none** | **all denied** |
| voice_audio_artifacts | INSERT, UPDATE state, DELETE (retention) | arwd | none |
| retention_runs | INSERT/UPDATE run rows | arw | none (global) |
| retention_run_tenants | INSERT (worker) | arwd | none |
| resume_dispatches | INSERT/UPDATE claim/outcome, DELETE (retention) | arwd | none |
| embedding_models | INSERT/UPDATE registry (model_registry) | **SELECT only** | **register/refresh denied** |
| checkpoints* | saver INSERT/UPDATE/DELETE | arwd | none |
| alembic_version, checkpoint_migrations | none (DDL/bookkeeping) | none | — read-only by design |

\* checkpoint_blobs / checkpoint_writes same.

### 1c. FK reproduction

The verifier's 11 cross-tenant cases (R14 report §2b + raw probe script),
rerun unchanged against the before DB: **all 11 accepted**
(`rowcount=1` each), including tenant-A `refresh_tokens` for a tenant-B user
and tenant-A rows referencing tenant-B documents/customers/conversations/
sessions. Separately, `POST /conversations` with tenant B's `customer_id`
returned HTTP 500 yet the row had committed (R14 N20a).

## STEP 2 — Grants (N19)

New revision **`c14b00000001`** (down `b7e4c1a9d2f5`), hex id so
`scripts/restore_rehearsal.sh`'s revision check accepts it:

- `messages`: +INSERT, UPDATE, DELETE. Policy tightened: conversation must
  belong to the caller's tenant **and** `sender_id` must be NULL or a user
  of the caller's tenant (USING + WITH CHECK).
- `user_roles`: +INSERT, UPDATE, DELETE. Policy gains the assigner check
  (NULL or caller's-tenant user) on top of the user check.
- `consent_records`: +SELECT, INSERT, UPDATE (no DELETE: erasure blanks
  fields and customer deletes cascade via FK).
- `dsr_requests`: +SELECT, INSERT (ledger rows are insert-only in app code).
- `voice_sessions`, `voice_connection_tickets`: +SELECT, INSERT, UPDATE,
  DELETE (lifecycle + retention purge).
- `embedding_models`: +INSERT, UPDATE (registry; never deleted).
- `interactions` policy gains a message check: `message_id` NULL or a
  message whose conversation belongs to the caller's tenant.
- Read-only-by-design allow-list (with reasons, owner-visible in the test):
  tenants, roles, permissions, permission_roles, alembic_version,
  checkpoint_migrations — see `READ_ONLY_BY_DESIGN` in
  `backend/tests/test_runtime_role_integration.py`.

Verified locally: fresh `upgrade head` ✓; `downgrade b7e4c1a9d2f5` then
`upgrade head` ✓ (grants revoked/restored exactly); upgrade against the
*before* DB (which contains the 11 FK-mismatch repro rows) fails loudly at
the FK revision's VALIDATE — see Step 3 — and rolls back, deleting nothing.

## STEP 3 — Cross-tenant FK integrity (N18)

Catalog audit (fresh DB `pg_constraint`, run log): 59 FKs total. Every edge
where child and parent both carry `tenant_id` (29 edges) converted in
revision **`c14b00000002`**:

- Parents gain `UNIQUE (tenant_id, id)`: users, customers, documents,
  approvals, interactions, voice_sessions (conversations already had it).
- Children reference `(tenant_id, parent_id) → parent (tenant_id, id)`,
  added `NOT VALID` then `VALIDATE`d. Existing delete actions preserved
  (CASCADE on refresh_tokens.user_id and consent_records.customer_id;
  column-scoped `ON DELETE SET NULL (session_id)` on artifacts so the
  NOT NULL `tenant_id` survives); approvals↔interactions keeps `use_alter`.
- Downgrade restores the exact original single-column FKs (names/actions)
  and drops the new uniques.
- Deliberately not composited (documented in the migration): children
  without `tenant_id` (`messages`, `user_roles` — parent-scoped policies,
  tightened in Step 2), `interactions.message_id` (parent has no tenant
  column; the interactions policy checks the message's conversation
  tenant), and global parents (tenants/roles/permissions/retention_runs).

Violations check: on the polluted before-DB, `upgrade head` fails at
`VALIDATE CONSTRAINT fk_approvals_tenant_requester_id` (the repro rows) and
the whole migration rolls back to `b7e4c1a9d2f5`. **No data was deleted.**
On consistent data (fresh DB, seeded graph) validation passes.

Permanent tests:

- `test_tenant_composite_fk_metadata.py` (every suite): model metadata
  carries every composite FK + parent unique.
- Catalog-generated live test in `test_runtime_role_integration.py`: for
  **every** composite FK in `pg_constraint`, a tenant-A child pointing at
  tenant B's parent is rejected, and a nonexistent parent id raises the
  **same** error (type + sqlstate + primary message) — no existence oracle.
- Verifier's 11 cases rerun after: the 10 tenant FK cases now all **fail**
  (`23503` FK violation / `42501` policy), e.g.
  `document_chunks … violates foreign key constraint "fk_document_chunks_tenant_document_id"`;
  the 11th (`retention_run_tenants` → global run) still succeeds **by
  design** (the run table is global; there is no tenant to bind).

## STEP 4 — Coverage under the runtime role

- CI `runtime-role` job now runs the **full** suite (`pytest -q`) with the
  app connected as `helix_app` → `SET role=helix_runtime` (owner only for
  migrations and DDL fixtures via the separate `TEST_DATABASE_URL` engines
  the fixtures already use). The superuser `verify` job is unchanged.
  `helix_runtime_test` is provisioned before migrations in both jobs.
  **No test is deselected.** Tests that cannot run as the runtime role were
  fixed to use the owner engine for DDL/setup only (checkpoint setup,
  catalog seeding, probe-role DDL) — listed in the commits, nothing skipped
  silently. Counts: see CI section below (the cross-tenant matrix runs in
  both jobs by design and is **not** double-counted).
- New `test_runtime_write_endpoints.py` (runtime job only, via the existing
  `HELIX_RUNTIME_INTEGRATION` collection gate — no new skip): enumerates
  **every** POST/PUT/PATCH/DELETE in `app.openapi()`, calls each as an
  authenticated tenant-A user on a runtime-role session, and asserts **no
  HTTP 500 and no permission-error leak** (4xx typed responses are fine).
  Curated bodies cover customers, conversations+messages+answer lifecycle,
  knowledge create/upload/update/reprocess, approvals create/decide, tool
  execution, voice ticket, refresh/logout/logout-all; deletes last.
  Service-level flows with no HTTP endpoint are covered directly:
  role assignment (user_roles write), consent record/withdraw, DSR
  export + erase (operator functions), voice session create/transition/
  ticket issue+consume, and the retention job (which also proves the
  ticket purge added in Step 2). There is no HTTP assign-role endpoint in
  the app (verified by grep) — that write is covered at the ORM level.
- Bugs this sweep found and fixed in app code (all would have 500'd under
  the runtime role): commit-then-refresh in approvals/customers/knowledge/
  tools/voice-session (Step 5 helper applied at all 8 sites), ingestion
  stage commits losing tenant context (session-level restore, below), and
  the answers pipeline returning expired instances after rollback.

## STEP 5 — Atomicity (N20a)

Root pattern: `commit(); refresh(obj)` — after commit the transaction-local
tenant GUC is gone, so under `helix_runtime` the refresh sees zero rows and
raises **after** the row persisted. Fix, applied at every site
(conversations, customers, approvals api+service, knowledge, tools,
voice session):

- Shared `commit_and_refresh` (`app/db/tenant_context.py`):
  flush → refresh → commit, **rollback on any failure**, then re-apply the
  tenant context.
- Session-level restore: `set_tenant_context` stashes the verified tenant
  on `session.info`; an `after_commit`/`after_begin` listener pair
  re-applies it on the next transaction of the same session (mid-request
  commits in ingestion/answers/auth keep working), and `after_rollback`
  clears the stash (rollback never resurrects a context — the
  transaction-local GUC tests still pass unchanged).
  `reset_tenant_context` clears the stash, so pooled sessions stay clean.
- Answers `PROCESSING_ERROR` path re-fetches fresh conversation/message
  instances after rollback instead of returning expired ones (previously
  `_answer_read` touched `.id` outside a greenlet → exception).
- Retention now deletes a purged session's tickets first and nulls
  artifact `session_id` before deleting the session (the composite FK's
  SET NULL would otherwise null the NOT NULL `tenant_id` on SQLite).
- Test: `test_conversation_atomicity.py` forces a failure after the first
  write (refresh raises) and asserts zero persisted rows, plus a success
  control. The API-level FK case (B customer) now fails at flush with the
  composite FK — nothing persists.

Documented boundary that intentionally stays: `authenticate_user` commits
counter/lockout updates mid-login via `_commit_keeping_tenant` (each commit
is a completed, deliberate unit — a later failure cannot un-count a failed
login attempt, by design).

## STEP 6 — Timing (N20b)

Inactive branch now pays `verify_password(password, DUMMY_HASH)` before
raising, identical in cost to the unknown-account path.

| Path | Before (R14, N=2 medians) | After (this host, 5 reps) |
|---|---|---|
| inactive, correct password | 41.5 ms | **66.5 ms** |
| unknown email | 97.3 ms | **63.6 ms** |
| known, wrong password | 109.5 ms | (throttled in the probe script; covered by the timing test) |

Absolute numbers vary by host load; the equality is the point — inactive is
no longer ~55 ms (one Argon2 verification) faster. Test:
`test_auth_timing_uniform.py` asserts the inactive median is ≥70% of the
unknown-account median over 5 reps (loose bound, by design).

## STEP 7 — Re-verification, restore, CI

- Verifier probe set rerun on the after DB (app as `helix_app`, current_user
  `helix_runtime`): all INSERT-B rows denied by policy (42501) — including
  messages/user_roles/consent/dsr/voice, which are now *writable* grants
  blocked by RLS rather than by missing privilege; all 10 tenant FK cases
  denied (23503); forged/absent context still sees 0 rows.
- `scripts/restore_rehearsal.sh` **unmodified** (sha256 verified identical
  before/after copy into the container) against a fresh target DB from a
  `pg_dump -Fc` of the after DB: **exit 0** —
  `migration_revision=c14b00000002`, `unvalidated_constraints=0`,
  `protected_tables_with_RLS=8`, `helix_runtime=NOSUPERUSER,NOBYPASSRLS`.
  (Revision ids are hex for exactly this script's `^[0-9a-f]{12}$` check.)
- Runbook gap fixed in text: E3 runbook §5 and `docker-compose.prod.yml`
  now give the literal `helix_app` LOGIN SQL + `SET role` GUC default and
  point `DATABASE_URL` at `helix_app`; the compose template previously
  showed direct `helix_runtime:PASS@` login, impossible for a NOLOGIN role.

### CI (filled from the actual runs)

- PR #11 heads: claim `b18077b` → run 47984065061 success;
  db `8ceb6b1` → run 47990924799 **failure** (intermediate state: model
  SET NULL phrase compile + old writable-table test; both fixed by the
  commits that follow);
  atomicity `803cfa6` → run 47991658053 **failure** (mypy annotations in
  tenant_context + the same superseded test); rename+tests+docs+ci+mypy
  pushed together → run 47991926215 failure (runtime job 1203 passed /
  **12 skipped** — one over the ceiling: `TEST_PARALLEL_DATABASE_URL`
  was missing from the runtime job env); parity fix `dedc9cc` →
  **run 47994327914 success on all three jobs**.
- Final-head counts (run 47994327914): verify job **1186 passed,
  11 skipped**; runtime-role job **1204 passed, 11 skipped** (the +18 are
  the runtime-only tests: revised runtime suite + write-endpoint suite;
  the cross-tenant matrix runs in both jobs by design and is not
  double-counted); smoke job green. This report commit is verified on
  its own run before merge.
- Local full-suite runtime run (CI-shaped env, before the last fixture
  fixes): 1205 passed / 10 failed — 7 live-provider tests against this
  host's unrelated Ollama listener (404; they skip in CI where no provider
  listens) and 3 retention cross-tenant seeds that violated the new
  composite FKs (fixed in the tests: tenant-correct actors + fixture grant
  for the messages policy subquery; targeted rerun 45 passed).

### NOT RUN carried from R14 (still open, unchanged wording)

Production-mode boot as `helix_runtime`, the HTTP `SET ROLE` app shape
end-to-end in a deployed compose (CI's `helix_app` shape is the test
equivalent), voice *websocket* audio flow, downgrade-then-upgrade on a
database containing pre-existing cross-tenant FK rows (by design it fails
validation — operator cleanup decision, not automated), and load testing.

## Bottom line

- N18: **FIXED, awaiting independent re-verification** (composite FKs +
  catalog test + verifier cases now denied).
- N19: **FIXED, awaiting independent re-verification** (grants migration;
  message posting and all app write paths work under `helix_runtime`).
- N20: **FIXED, awaiting independent re-verification** (atomic
  commit-refresh + session context restore; dummy verify on inactive path).
- N15 (reopened): its test basis is repaired (FK cases + own-tenant
  positives + reasoned allow-list) in the same commits; closure is **not**
  claimed by agent B.
- N8 and N13: untouched, held for the owner's written approval in
  `AGENTS.md` §1.

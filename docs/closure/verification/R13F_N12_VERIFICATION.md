# R13-F — N12 verification on `main` (2026-12-07)

**Provenance.** Performed by CodeBuddy (agent A) at the owner's direction, in
the agent C role. Agent C is a different client (GitHub Copilot) and did not
run this pass, and the author of the fix is the same agent that verified it.
This is therefore **self-verification, not an independent third-party
assessment**; it can support SELF-ASSESSED, never INDEPENDENTLY_SIGNED.

## Environment

- Fresh clone of `Hatemshalaby15071979/Helix-CX`, `main` at `8933f5b`
  (contains the fix at `438b07b`; parent `bb0b3a2`).
- Python **3.11.16** (CI parity), `uv sync --frozen --extra dev`.
- PostgreSQL 16 + pgvector, new database `helix_n12v`, migrated to the single
  head `b7e4c1a9d2f5` with a fresh HMAC secret.
- The app connects **directly** as `helix_runtime_test`: LOGIN, NOSUPERUSER,
  NOBYPASSRLS. No `SET ROLE`, no superuser fallback. `current_user` is the
  runtime role for every check below.
- Two tenants and four users seeded as the admin role (one email duplicated
  across tenants to exercise disambiguation).

## Result — 18/18 checks passed

```text
$ python /tmp/verify_n12.py
PASS  effective role is least-privilege — current_user=helix_runtime_test superuser=off bypassrls=False
PASS  RLS hides users without context — users visible=0; tenants visible=2 (N13 exposure, expected)
PASS  sign-in with tenant — HTTP 200
PASS  /auth/me returns the right tenant — HTTP 200 tenant=439aaf0e-…
PASS  cross-tenant access token refused — HTTP 401
PASS  sign-in without tenant (unique email) — HTTP 200
PASS  ambiguous email demands a tenant — HTTP 400 {"detail":"This email exists in several tenants; supply the tenant parameter"}
PASS  wrong tenant refused — HTTP 401
PASS  wrong password refused — HTTP 401
PASS  lockout counter persisted under RLS — failed_login_attempts=1
PASS  sign-in after a failure — HTTP 200
PASS  success writes are persisted under RLS — failed=0 last_login=2026-12-07 17:26:19.940102+00:00
PASS  refresh rotation — HTTP 200
PASS  refresh-token replay refused — HTTP 401
PASS  replay bumps token_version under RLS — token_version=2
PASS  logout — HTTP 204
PASS  refresh after logout refused — HTTP 401
PASS  no tenant context survives the request — tenant_id='' token_len=0 users_visible=0

18/18 checks passed
VERIFY_N12=OK
```

What each group proves:

- **Read path.** A correct credential authenticates under the runtime role,
  both with an explicit tenant and without one; an email present in two
  tenants is refused with the disambiguation error rather than guessed.
- **Write path.** The lockout counter, the reset on success, `last_login`, the
  refresh-token rotation, the replay revocation and `token_version` bump all
  persist, so the transaction-scoped tenant context survives the commits the
  sign-in flow makes.
- **Isolation.** A signature-valid token naming another tenant is refused; the
  same email under the wrong tenant is refused; a fresh connection sees no
  `app.tenant_id` / `app.tenant_token` and no user rows.
- **N13 is visible here.** `tenants` returns both rows without any context —
  the exposure the N13 decision is about, unchanged by this fix.

## Clean-database regression test

On a second fresh database, migrated the same way:

```text
$ TEST_HMAC_DATABASE_URL=… TEST_HMAC_RUNTIME_URL=… pytest tests/agents/test_hmac_tenant_context.py -q
7 passed in 1.13s
```

This includes `test_pg_app_login_under_runtime_role`, which calls
`authenticate_user` as the non-superuser role.

## CI evidence for the same commit

```text
$ gh run view 47870687633 --json headSha,conclusion -q '.headSha[0:7], .conclusion'
438b07b success        # 1170 passed, 11 skipped, 0 failed; smoke auth step 8/8 PASS
$ gh run view 47873150844 --json headSha,conclusion -q '.headSha[0:7], .conclusion'
bb0b3a2 success        # records commit
$ gh run view 47878141038 --json headSha,conclusion -q '.headSha[0:7], .conclusion'
8933f5b success        # this claim commit
```

## Harness caveat observed during verification

`backend/tests/conftest.py`'s session-scoped `async_engine` fixture runs
`Base.metadata.drop_all` at teardown against `TEST_DATABASE_URL`. Running the
suite against a migrated database therefore removes the business tables when
the session ends (the five `checkpoint_*` tables remain because they are not in
`Base.metadata`). It is harmless in CI, where the database is disposable, but
a verification or pilot database must not be shared with a pytest run. This
report used a dedicated database for the HTTP checks and a separate one for
pytest.

## Not verified here

- N15 — no write-side RLS test for `messages` / `user_roles` yet.
- Every authenticated endpoint under the runtime role; only the auth surface
  and `/auth/me` were exercised. Other routes share `get_current_principal`,
  which this pass did exercise.
- Any third-party independence. The external security assessment gate stays
  OPEN.
- N13 and N14 remain owner decisions.

## Verdict

N12: **PASS** under the least-privilege runtime role, on `main`, with CI green
on the exact commit. Verdict remains **NO-GO**; Tier 1 remains **NOT
AVAILABLE** until E2, the security gate and the owner's written risk
acceptance close.

# Canonical test-count source (F8)

**This is the single dated source for suite counts. Do not quote counts from the README, CI comments, evidence log, or Phase 13 historical tables — point to this file.**

| Measured (UTC+2) | Commit | Command | Result | Notes |
| --- | --- | --- | --- | --- |
| 2026-12-08 | `a20cc167705efa43b48cfd711cad9dd76cec450b` (R13-H records head; R13-G code already in `78f1640`) | GitHub Actions, run `47933765992`, three jobs | **`verify`: 1181 passed, 11 skipped, 0 failed**; **`runtime-role`: 90 passed, 0 failed**; `smoke`: 8/8 runtime-role auth checks | The 73-test `tests/test_cross_tenant_matrix.py` runs in **both** the `verify` job and the `runtime-role` job, so **the two numbers must not be added** — 90 is not a third disjoint suite. `runtime-role` = 13 `test_runtime_role_integration.py` + 4 `test_runtime_role_guard.py` + the same 73 matrix tests, with the app as `helix_runtime` (`helix_app` → `SET ROLE`) and migrations by the owner. `verify` moved 1170 → 1181 because the 4 guard tests and 7 destructive-fixture tests (N17) run there. `MAX_TEST_SKIPS=11` unchanged; the runtime-role file is `collect_ignore`d in the superuser run and consumes no skip. |
| 2026-12-07 | `438b07b24d8cec6b927486e52fb75180d92f6ae5` (R13-D: N12 tenant context on every auth path) | GitHub Actions `pytest -q` (CI service Postgres + Redis) | **1170 passed, 11 skipped, 0 failed** (258.38s) | Green run `47870687633`. +1 over the 1169 baseline: `test_pg_app_login_under_runtime_role` calls `authenticate_user` as the NOSUPERUSER/NOBYPASSRLS test role. The same run's smoke job asserted sign-in, `/auth/me`, refresh, logout and a cross-tenant refusal against the app running as `helix_runtime` (8/8 PASS). `MAX_TEST_SKIPS=11` unchanged. |
| 2026-12-06 | `3cb6d4b594cdba6a958ffbfa377c9f0f6a208695` (R13-A amended: N9 RLS + Argon2 t=6) | GitHub Actions `pytest -q` (CI service Postgres + Redis) | **1169 passed, 11 skipped, 0 failed** (258.32s) | Authoritative CI count on the green run `47698555564`. 11 skips are the real-provider/Ollama tests. `MAX_TEST_SKIPS=11` unchanged. |
| 2026-12-06 | `d0359633b1485b522200de0e128cf65fd4a45a7f` (R13-V report; documentation only after the R13-A code merge) | GitHub Actions `pytest -q` (CI service Postgres + Redis) | **1169 passed, 11 skipped, 0 failed** (252.65s) | Green run `47702996433`; this is the latest full-suite run in the R13-A/R13-V evidence chain. |
| 2026-12-06 | `fa3fc99d2d29cdcfbae9c1ffc9018e2785d1a8c2` (R13-V sign-out; documentation only) | GitHub Actions CI `Pytest` job (service Postgres + Redis) | **1169 passed, 11 skipped, 0 failed** (256.75s) | Green run `47704247256`; this was the latest completed main head before R13-C documentation commits. |
| 2026-12-06 | `b4566fbc68f4caa4579200a1fa02a289cb5d9a97` (R13-C status record; documentation only) | GitHub Actions CI `Pytest` job (service Postgres + Redis) | **1169 passed, 11 skipped, 0 failed** (285.74s) | Green run `47707727618`; this is the latest completed R13-C records head before the final sign-out commit. |
| 2026-12-06 | `1dd4d93` (R13-A amended: revert of the two R13-A test additions) | `cd backend && CI=true MAX_TEST_SKIPS=11 uv run --frozen --no-sync pytest -q` against a fresh PG16+pgvector DB on `localhost:55432` (roles `postgres`, `helix_runtime_test`), real Redis 56379, `alembic upgrade head` first (single head `3a4b5c6d7e8f`), 7 live-Ollama tests deselected | **1170 passed, 0 failed, 0 errors** (346.16s); 7 deselected | The 7 deselected tests are the real-provider tests that skip in CI when nothing listens on `:11434`; a local Ollama without the models makes them run here and fail on missing models, not on code. On the same fresh DB the full run (no deselect) was 1170 passed / 7 failed, all 7 in those live-provider tests. Skip ceiling unchanged at 11. |
| 2026-12-04 | `ff709bd` (R9-C: G22 content scrub + migration + flake fix) | `cd backend && CI=true MAX_TEST_SKIPS=11 … .venv311/bin/python -m pytest -q` against fresh PG16+pgvector DB `helix_r9c` (roles `postgres`, `helix_runtime_test`), real Redis 56379, `alembic upgrade head` first (single head `2f3b4c5d6e7a`) | **1087 passed, 11 skipped, 0 failed, 0 errors** (342.99s) | R9-C added 8 G22 tests and 3 production-template boot tests over the R9-B baseline; one pre-existing retention lock-reentry test was isolated (not skipped/weakened) so it no longer times out on the shared suite DB. `MAX_TEST_SKIPS` stayed at 11. |
| 2026-12-04 | `6d0b5e2` (post R9-B4; includes the 10 new R9-B tests) | `cd backend && CI=true MAX_TEST_SKIPS=11 … .venv311/bin/python -m pytest -q` against fresh PG16+pgvector DB `helix_r9` (roles `postgres`, `helix_runtime_test`), real Redis, `alembic upgrade head` first (single head `61e1c21fed6f`) | **1076 passed, 11 skipped, 0 failed, 0 errors** (291.60s) | Baseline at R8 was 1066 passed / 11 skipped; +10 = the 6 compose-network tests and 4 F3/F4/F5 tests added in R9-B. `MAX_TEST_SKIPS` stayed at 11. |

Skip ceiling: `MAX_TEST_SKIPS=11` (unchanged, never raised). All 11 skips are the real-provider/Ollama-dependent tests; none were added or weakened in R9-B.

**Latest completed head:** `a20cc167705efa43b48cfd711cad9dd76cec450b`
(run `47933765992`, all three jobs green). `verify` measured 1181 passed,
11 skipped, 0 failed; `runtime-role` measured 90 passed. The 73 cross-tenant
matrix tests are inside both counts — do not add them.

**Counts must not be combined across jobs.** A green run is a set of jobs, each
with its own count. Only `verify` is the full suite; `runtime-role` is a subset
of it plus the runtime-role-only files. The R13-A code commit, R13-V report,
R13-V sign-out and R13-C records head each measured 1169 passed, 11 skipped,
0 failed.

Exact environment used for the measurement:

```
CI=true MAX_TEST_SKIPS=11
TEST_DATABASE_URL=postgresql+asyncpg://postgres:pg@localhost:55432/helix_r9
TEST_POSTGRES_DATABASE_URL=…same…
TEST_PARALLEL_DATABASE_URL=…same…
TEST_HMAC_DATABASE_URL=…same…
TEST_HMAC_RUNTIME_URL=postgresql://helix_runtime_test:helix_runtime_test@localhost:55432/helix_r9
DATABASE_URL=…same as TEST_DATABASE_URL…
REDIS_URL_TEST=redis://localhost:56379/0
REDIS_URL=redis://localhost:56379/0
TENANT_CONTEXT_HMAC_SECRET=<CI test double, not a deployable key>
```

The HMAC value above is the same unmistakably-patterned test double used in `.github/workflows/ci.yml`; no production credential appears here. CI on the pushed commit is the live confirmation of this count; update this file from a measured run, never from memory.

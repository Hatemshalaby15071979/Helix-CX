# R13-A (amended) report — green main, N9, N10, N11, N8

**Agent:** OpenCode (agent B, code/tests). **Branch:** `agent/B/r13a`.
**Verdict: NO-GO unchanged. Tier 1: NOT AVAILABLE.**
**Result: PARTIAL** — Steps 1–4 done and merged with green CI; **N8 not done**.

No test or lint rule was weakened: no `noqa`, no per-file ignores, no ruff
config change, no skip added. `MAX_TEST_SKIPS` stayed 11.

---

## Step 1 — restore green main (DONE)

`1720f92` failed Ruff with 71 violations, all in
`backend/tests/test_phase7_security.py`. I reverted **only** the two
`backend/tests` files of that commit (`git revert -n 1720f92`, then restored
`AGENTS.md` and `docs/closure/evidence.md` to HEAD and committed only the tests).
No history was rewritten.

- Repo: `test(security): revert R13-A messages tests` (`1dd4d93`).
- Local: ruff check + format clean; fresh-DB suite **1170 passed, 0 failed**
  (7 live-Ollama tests deselected; they skip in CI).
- PR #8 merged on green CI: branch run `47690518956` (success), main run
  `47691641359` on `dea8e39` (success).

## Step 2 — N9: DB-level isolation (DONE)

Probe as the runtime role on a fresh DB seeded with 2 tenants (A=3, B=2):

| Context | before | after |
|---|---|---|
| no context | messages=5 | **0** |
| valid tenant A | messages=5 | **3** |
| forged token | messages=5 | **0** |

`conversations` was already correct (0 / 1 / 0), which proves the leak was
specific to `messages`.

### Unprotected-table audit (runtime role, catalog-driven)

Tables the runtime role can reach with **no RLS**: `messages`, `user_roles`,
`tenants`, `embedding_models`, `permissions`, `roles`, `retention_runs`.

| Table | Classification | Action |
|---|---|---|
| `messages` | tenant-owned via `conversations` | **fixed** (RLS + FORCE, EXISTS policy) |
| `user_roles` | tenant-owned via `users` (same leak class) | **fixed** (RLS + FORCE, EXISTS policy) |
| `tenants` | tenancy root, read pre-auth (`authentication.py:resolve_tenant`) | allow-listed (metadata only; scoping it would break login) |
| `embedding_models` | global catalogue | allow-listed |
| `permissions`, `roles` | global definitions | allow-listed |
| `retention_runs` | global worker log, aggregate counters only | allow-listed |

Migration `b7e4c1a9d2f5` (single linear chain). `EXPLAIN` after shows the RLS
subplan using `uq_conversations_tenant_id`; `messages(conversation_id)` is
already the leading column of `ix_messages_conversation_time`. Downgrade/upgrade
verified (`rls=t force=t` after re-upgrade).

New test `tests/test_rls_catalog_coverage.py` generates the table list from the
catalog and fails if any runtime-reachable table lacks RLS+FORCE+policy without
an allow-list reason. `test_cross_tenant_matrix.py` now has
`PARENT_SCOPED_TABLES` (messages, user_roles) instead of calling them shared.

## Step 3 — N10: unmodified restore (DONE)

Fresh source → `pg_dump -Fc` → isolated target container, roles per the runbook,
grants from the dump, client container. The **unmodified**
`scripts/restore_rehearsal.sh` exits **0**:

```
migration_revision=b7e4c1a9d2f5
unvalidated_constraints=0
messages:rls=true
protected_tables_with_RLS=8
helix_runtime=NOSUPERUSER,NOBYPASSRLS
```

The script's 8-table expectation is now correct because `messages` has RLS.
**No script change.** (`messages:rls=true` was the only missing piece.)

## Step 4 — N11: Argon2 (DONE)

Median of 20 hashes at m=19456, p=1:

| time_cost | median |
|---|---|
| 2 (old) | 20.2 ms |
| 4 | 38.6 ms |
| 5 | 48.0 ms |
| **6 (new)** | **57.5 ms** |

Chosen `ARGON2_TIME_COST=6` (clears the E3 50 ms target, still inside the
config bound ≤10, above the OWASP minimum of 2). Memory is unchanged
(19456 KiB ≈ 19 MiB per hash); 8 concurrent hashes peak at ~148 MiB.
Rehash-on-login was already implemented and tested
(`test_parameter_change_rehashes_on_login`). Updated `.env.example` and the two
tests that asserted the old default.

## Step 5 — N8: reproducible speech image (NOT DONE)

Not completed in this session. It requires pinning the tashkeel model by
URL+sha256, baking the Piper voice into the HF cache at image build, rebuilding
from scratch, and running the harness 3× (60 phrases × 3) to report CER/p95.
The pinned assets are the 63 MB `ar_JO-clartts-medium.onnx` plus
`libtashkeel_model.ort` (both under the 200 MB threshold), but the image
rebuild and three full harness runs were not feasible here. **N8 stays OPEN and
E1 stays OPEN.**

---

## CI

- PR #8 (green main): branch `47690518956`, main `47691641359` (both success).
- PR #9 (N9 + N11): branch `47698555564` on `3cb6d4b` (both jobs success),
  main merge `82c18a9`.
- The suite count on the green CI run: **1169 passed, 11 skipped, 0 failed**.

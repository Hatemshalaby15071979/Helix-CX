> **ARCHIVED 2026-12-05 (R11-A).** This is the R0–R8 closure stage plan,
> preserved as evidence of what was executed. It is **superseded** by the
> active plan at [`../../PLAN.md`](../../PLAN.md). Do not follow this file.

CONTEXT RESET. Your earlier inputs lost the stage plan. Here it is in full. FIRST ACTION: save this entire message verbatim to docs/closure/PLAN.md, commit it ("docs(closure): persist stage plan"), push, and re-read it at the start of every stage. Existing labels: keep your corrected labels (S0a, S0b, S1 = ignore/secret scan, E1 = live voice evidence). The stages below are authoritative; your earlier work stays DONE where evidence exists.

=== RULES ===
1. Evidence over assertion: never write SATISFIED/PASSED/DONE without a command you ran and pasted output for.
2. Re-verify each finding before changing it; if it no longer reproduces, say so and skip.
3. Git safety: no reset, amend, force-push, checkout -- ., stash drop, clean. Explicit `git add <paths>`. Small commits `type(scope): summary (Gx)`. Never rewrite pushed history.
4. Scope: only what is listed. No refactors beyond listed gaps.
5. No secrets; placeholders only. Never echo secret values.
6. Never weaken tests, lint or guardrails. MAX_TEST_SKIPS may only go down.
7. Clean-room: "tests pass" counts only from a fresh clone, `uv sync --frozen`, Python 3.11, PG16+pgvector (production roles plus helix_runtime_test), real Redis, fresh DB, full suite, no subset. CI on the pushed commit also counts. Fix the local shared-DB RLS flakiness (4 failures when a DB is reused) by making test DB setup isolated and idempotent, not by skipping.
8. Workarounds that make tests/CI pass are reported as findings and checked against the production path.
9. Schema changes = new Alembic revision on the single linear chain (exactly one head); test on a fresh DB and as an upgrade from the current head; never edit applied revisions.
10. New dependencies: pyproject, `uv lock`, `uv lock --check`, pip-audit; report new findings; never silently allowlist.
11. External gates (E1 sign-off, E2 screen-reader review, E3 infrastructure, E4 restore rehearsal, owner deployment authorization) are owner-owned. You may collect technical evidence and prepare runbooks. Never mark a gate complete or sign the approval register. Overall verdict stays NO-GO while any is open.
12. Mark anything not run as NOT VERIFIED.
13. Remote: only `origin`. Never force-push, delete remote refs, or change repository settings, secrets or branch protection. Push after each stage and wait for CI green (max 5 fix iterations per stage, report each).
14. Synthetic data only in tests.

=== STOP CONDITIONS (ask me only for these) ===
Clean-room suite fails and the cause is not trivially yours; a secret is found; push/auth failure; a decision conflicts with reality; you need credentials/infrastructure that don't exist; an action is destructive or irreversible; a guardrail/test would have to be weakened; CI red after 5 iterations. Otherwise proceed without asking.

=== DECISIONS (pre-approved) ===
D1 G7 retention corrections (base G7 exists: one-shot service, advisory lock, per-tenant RLS, voice_retention tables):
 - Add `--loop` mode to `python -m app.services.retention`: interval default 1h with jitter, clean exit on SIGTERM, still using the advisory lock; add it as a `retention` service in docker-compose.prod.yml (restart policy; liveness healthcheck = last successful run within 2x interval, from retention_runs or a heartbeat file) and in the smoke stack; document in docs/DEPLOYMENT.md and both .env.example files. Tests: SIGTERM clean exit; loop re-entry with the lock held elsewhere.
 - Guardrail: retention days >=1, or 0 only with non-empty RETENTION_WAIVER_REASON logged at startup. Test that prod compose cannot start without one of them.
 - Transcript inventory: list EVERY place transcript/conversation content is stored (voice tables, chat messages, LangGraph checkpoint tables, outbox payloads, audit event details, logs). For each: location, whether retention purges it, the test proving it. Anything uncovered: extend the purge (same RLS/tenant rules) or record a numbered new gap (G16+) with a recommended decision. Never leave it unstated.
 - Audio persistence (VoiceAudioArtifact/store_audio_frame) must be OFF by default in every template, compose file and the smoke stack; production may enable it only with explicit VOICE_STORE_AUDIO=true and an absolute VOICE_AUDIO_STORAGE_ROOT; guardrail test. Record in evidence as an owner privacy decision (it stores recordings of real people; privacy sign-off required before enabling).
 - app.retention_tenant_ids() SECURITY DEFINER: verify and paste search_path pinned, EXECUTE revoked from PUBLIC and granted only to the runtime role, returns only tenant ids; test that PUBLIC/unrelated roles cannot execute it.
 - CI tests (not manual SET ROLE): extend test_rls_integration.py to cover voice_audio_artifacts, retention_run_tenants and other new tenant tables, plus a retention test proving tenant A's context never deletes tenant B's rows. Not skippable in CI.
D2 G8 Argon2id (password hashing is currently bcrypt/passlib):
 - argon2-cffi; parameters at or above OWASP minimum (e.g. m=19456 KiB, t=2, p=1); benchmark here and record values and timing; configurable.
 - Verify-both: detect hash prefix; legacy bcrypt verifies via the bcrypt library directly (drop passlib if nothing else needs it). On successful legacy login, transparently rehash to argon2id (PASSWORD_REHASH_ON_LOGIN, default true). New code never creates bcrypt hashes. No forced reset.
 - Ensure the hash column fits an argon2id string; migrate if not (Rule 9).
 - Unknown-user login performs a dummy argon2 verify for uniform timing.
 - Keep the 72-byte handling only on the legacy path with identical observable behavior.
 - Document rollback: verify-both stays at least one release; rolled-back code without argon2 cannot verify rehashed users.
 - Tests: legacy verifies and upgrades; new hashes are argon2id; wrong password fails; parameter change triggers rehash; unknown-user path; long-password edge cases.
D3 G10 duplicate resume (inline resume api/agents.py ~207-253 and the dispatcher resume_dispatcher.py ~212-236 can both process the same PENDING outbox row):
 - FIRST write a failing test running both against the same PENDING row on real Postgres.
 - Fix with an atomic claim: UPDATE ... SET status='CLAIMED', claimed_by, claimed_at WHERE status='PENDING' ... RETURNING, plus a lease timeout so a crashed claimer's row is reclaimable, and a terminal status on completion. Exactly one party processes a row; the loser is a clean no-op. Keep tool-level idempotency. Do not just disable the worker.
 - Acceptance: concurrency test (inline + 2 dispatcher workers, N rows): each row exactly once; no duplicate audit entries; lease-expiry reclaim test.
D4 Release: tag v0.1.0-rc1 only after the final local clean-room run AND green GitHub Actions on that exact commit; push the tag by name.

=== STAGES (run in order; push and check CI after each) ===
R0 Persist this plan (above). Print the stage ledger once more with the corrected labels.
R1 G7 corrections per D1.
R2 G8 per D2.
R3 G10 per D3.
R4 Remaining engineering gaps and governance: re-verify G9 and every other open Gx (including any G16+). Reconcile agents.md, BUILD_LEDGER.md, IMPLEMENTATION_STATUS.md to one authoritative status for Phases 4-13 plus all closure work (append and mark superseded; preserve the user's historical hunks). Add root SECURITY.md. Add THREAT_MODEL.md derived from the real code (tenant isolation/RLS, HMAC tenant context and the G15 secret lifecycle, voice tickets and origin checks, tool approvals and idempotency, token handling, data retention, supply chain), not boilerplate. Add root LICENSE. Fix contradictory env docs. Resolve the CI Node-20 deprecation annotation if a pinned action update is available (verify commit SHAs).
R5 E1 follow-up (technical only): re-run the locality check after I disable VoiceStudio cloud/analytics myself (I will say when); otherwise keep "locality NOT VERIFIED". Add a dialect test only if I name a dialect. Investigate the TTS stall (phrase 2 returned 0 bytes): reproduce, classify, and confirm the adapter treats empty audio as a failure rather than success. Add that as a test.
R6 External-gate runbooks (prepare only) for E1 (production-provider live test and sign-off), E2 (human screen-reader review of the 18 workflows), E3 (infrastructure, TLS, secrets, monitoring, including the G15 secret generation/rotation prerequisites and treating any DB that ever held the dev secret as compromised), E4 (production-equivalent restore with RPO/RTO): prerequisites, exact commands, evidence to capture, pass/fail criteria, rollback; plus a restore-rehearsal script and a deployment change-record template; plus a GitHub repo hardening checklist for me to do manually (branch protection, required CI check, secret scanning, Dependabot, keep private). Approval register stays unsigned.
R7 Release candidate: (a) CHANGELOG and release notes; (b) final fresh-clone clean-room run of everything: uv lock --check, ruff check+format, alembic fresh-DB upgrade (production roles only) + single head + downgrade/upgrade cycle, full pytest with skip breakdown, image build and `import app.main` as non-root, `docker compose -f docker-compose.prod.yml config` with stub env, smoke stack boot including the retention service, pip-audit + allowlist check, SBOM; (c) docs/PRODUCTION_READINESS_AUDIT_2026-11-30.md = original audit plus closure table for EVERY gap G1-G16+ (Gx -> commit SHA(s) -> verifying command -> pasted result; no row without evidence), and re-run the Phase 13 Go/No-Go checklist correcting what the audit said was overstated; engineering SATISFIED only with evidence; E1-E4 and the approval register stay open; verdict NO-GO; (d) commit, push, wait for green CI on that exact commit, then tag v0.1.0-rc1 and push the tag by name.

=== REPORTING ===
After each stage append evidence to docs/closure/evidence.md (append-only) and print: findings re-verified, commits, acceptance table (criterion -> command -> output -> PASS/FAIL), CI run status, new findings (numbered), NOT VERIFIED. Continue automatically unless a STOP CONDITION fires. At the end print a consolidated report: stage table, closure table summary, remaining open items split into engineering (none expected) and owner-owned gates, and the exact inputs I must provide.

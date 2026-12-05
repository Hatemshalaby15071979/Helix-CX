# Release Notes — v0.1.0-rc2

**Date:** 2026-12-05
**Verdict:** **NO-GO for production deployment** (engineering RC; owner/external
gates open)
**Supersedes:** `v0.1.0-rc1` as the current engineering candidate. rc1 remains
documented as history in [`RELEASE_NOTES_v0.1.0-rc1.md`](RELEASE_NOTES_v0.1.0-rc1.md).
**Schema head:** `2f3b4c5d6e7a` (rc1: `61e1c21fed6f`).

## What this RC contains

- **G22 content retention** — approval and interaction content is scrubbed after
  a configurable window; rows are kept and marked `scrubbed_at`; `LEGAL_HOLD`
  refuses every delete and scrub; audit-details scrub is dry-run first. Migration
  `2f3b4c5d6e7a`, eight tests.
- **Second-repo-audit fixes** — `mypy app` runnable and enforced (F1); provider
  egress isolated on a separate network (F2); dead `./init-scripts` mount
  removed (F3); `CMD` honours `UVICORN_WORKERS` (F4); stale chat-purge comment
  corrected (F5); access-token window documented (F6); canonical test-count
  source (F8); Dependabot and CODEOWNERS (F10).
- **Speech-provider evaluation kit** — provider-neutral harness, 60 synthetic
  Arabic phrases, owner-decided thresholds, resource sampler, mock and failure
  injection, plus a licence/Arabic selection framework. Measurement only; no
  provider accepted.
- **Penetration-test preparation pack** — scope, rules of engagement, synthetic
  test environment, 21 priority cases, remediation template and vendor
  questionnaire. The independent test has **not** been performed.
- **Reviewer documentation** — `PROJECT_OVERVIEW.md`, `DECISIONS.md`, and a
  rewritten README with an architecture diagram and an explicit gate table.

## What this RC does NOT authorize

- No production deployment.
- No provider-portable voice sign-off. E1 technical evidence is VoiceStudio-local
  only; owner sign-off is pending; it is not valid for any other provider.
- No human screen-reader sign-off (E2).
- No production infrastructure/TLS/secrets/monitoring sign-off (E3).
- No production-equivalent restore/RPO/RTO sign-off (E4).
- No independent security assessment. The pack is preparation, not an audit.
- No deployment approval register signatures. The register is intentionally
  empty.

## Verification

- Full suite: **1087 passed, 11 skipped, 0 failed** at `ff709bd` (fresh
  PostgreSQL 16 + pgvector, real Redis). `MAX_TEST_SKIPS` stayed at 11.
- Green CI on the exact rc2 commit, and a fresh-clone clean-room run of the D4
  release checks on that commit. Commands and output are in
  [`closure/evidence.md`](closure/evidence.md).

## Required owner inputs before any GO consideration

1. E1 signed live-provider STT/TTS report for the intended production provider.
2. E2 signed human screen-reader checklist (18 workflows).
3. E3 provisioned/validated production infrastructure with the G15 secret
   prerequisites.
4. E4 production-equivalent restore rehearsal with RPO/RTO evidence.
5. G18 audit horizon/legal-hold decision; G19 operator log policy evidence.
6. Manual GitHub hardening (branch protection, required CI check, secret
   scanning, Dependabot, private repo) and a named deployment approval.

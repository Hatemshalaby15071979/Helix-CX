# Changelog

## v0.1.0-rc2 (2026-12-05) - Release candidate (NO-GO)

Second engineering release candidate. **Not authorized for production
deployment.** Supersedes `v0.1.0-rc1` as the current engineering candidate; rc1
remains documented as history. Schema head `2f3b4c5d6e7a` (rc1:
`61e1c21fed6f`).

### Added
- G22 content retention: approval and interaction content is scrubbed after a
  configurable window; rows are kept and marked `scrubbed_at`; `LEGAL_HOLD`
  blocks every delete and scrub; audit-details scrub is dry-run first (R9-C).
- On-premises speech-provider evaluation kit (`ops/voice-evidence/provider_eval/`)
  and a licence/Arabic selection framework (R9-E).
- Penetration-test preparation pack with scope, rules of engagement and 21
  priority cases (R9-F).
- Reviewer documents: `docs/PROJECT_OVERVIEW.md`, `docs/DECISIONS.md`, and a
  rewritten README with an architecture diagram and gate status (R9-G).

### Changed
- `mypy app` is runnable and enforced in CI; the per-module baseline is
  documented (F1).
- Provider egress is a separate network attached only to `api`; DB and Redis
  stay internal (F2). Dead `./init-scripts` mount removed (F3); `CMD` honours
  `UVICORN_WORKERS` (F4); stale chat-purge comment corrected (F5).
- Access-token window documented (F6); Dependabot and CODEOWNERS added (F10);
  canonical dated test-count source (F8).
- Readiness audit: G22 closed (engineering); independent security assessment
  recorded as NOT DONE; VoiceStudio suitability findings N4/N5 added (R9-D).

### Fixed
- Retention lock-reentry test isolated from the shared suite database (no skip,
  no weakened assertion) after a CI timeout.

### Verification
- Full suite: **1087 passed, 11 skipped, 0 failed** at `ff709bd` (fresh
  PostgreSQL 16 + pgvector, real Redis). `MAX_TEST_SKIPS` stayed at 11.
- A fresh-clone clean-room run and green CI on the rc2 commit are recorded in
  `docs/closure/evidence.md`.

### Open (owner/external)
- E1 speech provider acceptance; E2 screen-reader review; E3 infrastructure;
  E4 restore rehearsal; independent security assessment; owner authorization.
- G18 audit horizon and G19 operator log policy remain owner-owned.

## v0.1.0-rc1 (2026-12-04) - Release candidate (NO-GO)

Engineering closure candidate for Helix-CX. **Not authorized for production deployment.** External owner gates E1–E4, approval register, G18 audit horizon, and G19 log policy remain open.

### Security / isolation
- Replaced python-jose with PyJWT; added JWT security tests (G14).
- Enforced production config guardrails, placeholder rejection, OTEL waiver controls (G6/G13).
- Tenant HMAC secret lifecycle hardened: refuse public dev secret, runtime fail-closed, rotation/preflight, CI test double (G15).
- Argon2id password hashing with legacy bcrypt verification and upgrade-on-login (G8).
- Audit detail redaction; audit events never purged by retention job (G18 redaction; horizon owner-owned).

### Reliability / data lifecycle
- Live/ready health probes and healthcheck alignment (G5).
- Voice/chat/outbox retention with tenant-scoped RLS purge, fail-on-partial, advisory lock, loop service (G7/G16/G17/G20/G21).
- Resume dispatch atomic claim prevents duplicate inline/dispatcher execution; lease reclaim (G10).
- Embedding/schema live dimension guard (G12).

### CI / build / governance
- Root CI workflow with pinned actions (Node 24 compatible), frozen import guard, MAX_TEST_SKIPS ceiling, smoke boot, SBOM/audit (G1/G3/G11).
- Added SECURITY.md, THREAT_MODEL.md, LICENSE; reconciled status/governance docs; closure evidence trail in `docs/closure/evidence.md` (G9/R4).
- Production readiness audit + closure table: `docs/PRODUCTION_READINESS_AUDIT_2026-11-30.md`.

### Open (owner/external)
- E1 live STT/TTS provider evidence + owner sign-off (technical VoiceStudio evidence only; not provider-portable).
- E2 human screen-reader review (18 workflows).
- E3 production infrastructure/TLS/secrets/monitoring.
- E4 production-equivalent restore with RPO/RTO.
- G18 audit retention horizon/legal hold decision.
- G19 operator log retention/redaction/access policy evidence.
- Deployment authorization / approval register.

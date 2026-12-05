# Release Notes — v0.1.0-rc1

> **Historical:** superseded as the current engineering candidate by
> [`v0.1.0-rc2`](RELEASE_NOTES_v0.1.0-rc2.md). Kept unchanged for traceability.

**Date:** 2026-12-04  
**Verdict:** **NO-GO for production deployment** (engineering RC; owner/external gates open)

## What this RC contains
- Closure evidence for gaps G1–G21 recorded in `docs/PRODUCTION_READINESS_AUDIT_2026-11-30.md` and `docs/closure/evidence.md`.
- Security hardening: PyJWT, Argon2id, tenant HMAC lifecycle guards, production config guardrails, audit redaction.
- Data lifecycle controls: tenant-scoped retention for voice/chat/outbox, atomic resume dispatch claim, health probes.
- CI/reproducibility: pinned GitHub Actions, frozen dependency/import checks, Docker build, stub-provider smoke boot, SBOM/audit.

## What this RC does NOT authorize
- No production deployment.
- No provider-portable voice sign-off (E1 technical evidence is VoiceStudio-local only; owner sign-off pending).
- No human screen-reader sign-off (E2).
- No production infrastructure/TLS/secrets/monitoring sign-off (E3).
- No production-equivalent restore/RPO/RTO sign-off (E4).
- No deployment approval register signatures.

## Required owner inputs before any GO consideration
1. E1 signed live-provider STT/TTS report (intended production provider).
2. E2 signed human screen-reader checklist (18 workflows).
3. E3 provisioned/validated production infrastructure with G15 secret prerequisites.
4. E4 production-equivalent restore rehearsal with RPO/RTO evidence.
5. G18 audit horizon/legal hold decision; G19 operator log policy evidence.
6. Manual GitHub hardening (branch protection, required CI check, secret scanning, Dependabot, private repo) and named deployment approval.

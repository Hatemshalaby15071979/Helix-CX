# Changelog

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

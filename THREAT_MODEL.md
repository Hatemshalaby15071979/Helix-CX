# Helix-CX threat model

This document summarizes the security boundaries visible in the repository. It
does not claim production validation. Recheck it when authentication, tenant
context, voice transport, tool execution, retention, or deployment changes.

## Assets

- Tenant-scoped customer, conversation, message, document, approval, audit,
  voice-session and agent-checkpoint data.
- Authentication credentials, JWT signing material, tenant-context HMAC key,
  provider credentials, database/Redis credentials, and one-time voice tickets.
- Approval state and idempotency records for actions that change customer data.
- Build inputs, dependency lockfile, container image, and CI artifacts.

## Trust boundaries and controls

### Tenant identity and database access

Authenticated API dependencies construct a `Principal`; tenant identity comes
from that principal rather than a caller-provided tenant field. PostgreSQL RLS
policies call the HMAC-verifying `app.current_tenant_id()` SECURITY DEFINER
function. The migration pins its search path and stores the HMAC secret in a
table unavailable to the runtime role. `set_tenant_context()` sets tenant id
and token transaction-locally. Startup validation tests that valid tokens are
accepted and forged, mismatched, and public development-key tokens fail closed.

The runtime role is restricted and does not own tables or bypass RLS. A
compromised application process can use its configured HMAC key and database
credential, so it remains inside the trusted computing base. Database
superusers and migration credentials can bypass RLS and require separate
operator controls. Every background deletion path must set tenant context and
include an explicit tenant predicate where privileged connections can bypass
RLS.

### G15 tenant-secret lifecycle

Production migrations require a fresh `TENANT_CONTEXT_HMAC_SECRET` (at least 32
bytes, hex encoded), reject the deterministic development key and the test-only
`HELIX_ALLOW_DEV_TENANT_SECRET=1` hatch, and verify the stored secret matches
the supplied key. Rotation uses `scripts/rotate_tenant_secret.sh`; rotation
invalidates tokens signed by the old key. If a database ever held the public
development key, treat it as compromised: rotate it with an operator-generated
key, re-establish tenant sessions, and verify the startup probe before use.
The hatch is for tests only and must not be supplied in production.

### Authentication and tokens

Passwords are created with Argon2id at configured minimum parameters. Legacy
bcrypt hashes are verified through the bcrypt library and upgraded on successful
login when rehash is enabled. Unknown-user login performs dummy Argon2 work.
Access/refresh JWTs have required claims and refresh-token rotation/replay
tracking; signing secrets must be generated and injected by the operator. Tokens
and secrets must not be logged.

**Access-token exposure window:** `ACCESS_TOKEN_EXPIRE_MINUTES` defaults to **30**
(`backend/app/core/config.py`, production compose). A captured access token
remains valid for that whole window; refresh rotation does not retroactively
shorten it. There is no access-token denylist in this release: `/auth/logout/all`
invalidates live tokens by bumping `token_version`, while `/auth/logout` revokes
one refresh token. Operators who need a shorter window should set
`ACCESS_TOKEN_EXPIRE_MINUTES` lower (e.g. 10) and confirm clients refresh
correctly; the trade-off is more refresh traffic and tighter clock-skew
requirements. This does not close the broader session-policy decisions owned by
the deployment operator.

### Voice tickets and WebSocket origin

Voice is disabled by default. A connection ticket is random, short-lived,
persisted as a SHA-256 hash, bound to tenant, actor and voice session, and
redeemed under a row lock once. Production rejects disallowed WebSocket Origins
against configured CORS origins. A ticket is a bearer credential until expiry;
TLS, restrictive browser origins, short TTLs, and log redaction remain required.
Persisted audio is disabled by default; enabling it requires an explicit setting
and absolute storage root and needs owner privacy sign-off.

### Agent tools and approvals

Tool definitions specify permissions, approval requirements and idempotency.
Direct dispatch refuses approval-required tools. Approved execution validates
persisted approval state and tenant ownership, then uses idempotency keys and
audit records. Outbox work is atomically claimed with a lease so inline resume
and dispatcher workers cannot process the same pending row concurrently.
Authorization and idempotency remain application controls; a compromised app
process or privileged database operator is outside this boundary.

### Retention and stored content

The retention worker uses an advisory lock, per-tenant context, explicit tenant
predicates and bounded deletion batches. Voice transcripts, chat messages and
expired conversations, LangGraph checkpoint state, audio (when explicitly
enabled), and old terminal outbox rows have documented purge paths and tests.
The outbox stores identifiers and scheduling state, no message payload. Audit
details are redacted at write time and audit rows are retained indefinitely until
the owner sets a horizon. Operator log retention and legal holds are external
deployment responsibilities. See [`docs/closure/transcript_inventory.md`](docs/closure/transcript_inventory.md).

### Supply chain and deployment

`backend/uv.lock` freezes Python dependencies; CI checks the lock, runs Ruff,
tests against PostgreSQL/Redis, builds the image, checks dependency advisories,
and emits an SBOM. Workflow actions use immutable commit SHAs. The Docker image
runs as a non-root user. These checks do not prove repository settings, production
secrets, TLS, network policies, image provenance enforcement, backups, or a live
deployment. The owner should apply the repo-hardening checklist in the external
gate runbooks.

## Residual risks and release state

- Production infrastructure, TLS/proxy, secret provisioning/rotation, monitoring,
  and restore rehearsal have not been owner-accepted in this repository.
- Human screen-reader acceptance and production-provider voice sign-off remain
  open. Voice locality is NOT VERIFIED until the owner disables cloud/analytics
  and requests a rerun.
- The audit retention horizon is NOT SET; records are kept indefinitely.
- G9 is closed against the original audit findings: stale phase-status docs,
  incorrect OTLP_ENDPOINT documentation, and missing root SECURITY.md,
  THREAT_MODEL.md and LICENSE. See the R4-close evidence and linked commits.

The current release decision remains **NO-GO** until required external gates and
the approval register are completed by their owners.

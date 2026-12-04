# Security policy

## Reporting a vulnerability

Do not open a public issue with exploit details. Send a private report to the
repository owner through GitHub's private vulnerability reporting channel. Include
the affected commit, a concise impact statement, reproducible steps, and any safe
mitigation. Do not include customer data, credentials, or live exploit payloads.

The repository does not publish a response-time or remediation SLA. Do not test
against systems or data you do not own or have written authorization to assess.

## Supported deployment boundary

This repository contains application code and deployment templates; it does not
represent an authorized or verified production deployment. See
[`THREAT_MODEL.md`](THREAT_MODEL.md), [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md),
and [`docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md).
The current release decision is **NO-GO** while owner-owned gates remain open.

## Security controls and limitations

- PostgreSQL tenant isolation uses row-level security and an HMAC-authenticated
  tenant context. The application derives tenant identity from authenticated
  principals; the database verifier rejects forged context and the runtime role
  cannot read its verification secret.
- **Access-token window:** the default is **30 minutes**
  (`ACCESS_TOKEN_EXPIRE_MINUTES=30` in `backend/app/core/config.py`, also the
  production-compose default). A stolen access token is usable until it expires;
  refresh-token rotation and replay tracking limit the longer-lived credential,
  but do not shorten an already-issued access token. Deployments that need a
  smaller exposure window should set `ACCESS_TOKEN_EXPIRE_MINUTES` to a shorter
  value (for example 10) in the environment; lowering it increases refresh
  traffic and requires clients to handle expiry transparently. There is **no
  access-token denylist/revocation list** in this release; to invalidate live
  access tokens immediately, use `/auth/logout/all`, which bumps `token_version`.
- Voice connection tickets are short-lived, stored as hashes, bound to tenant,
  actor and session, and redeemed once. WebSocket Origin checks use configured
  origins in production.
- Sensitive tools require approval and idempotency at the approval execution
  boundary. Direct tool dispatch refuses tools marked as approval-required.
- Retention purges voice/chat/checkpoint and terminal outbox data under tenant
  scope. Audit records are redacted at write time and retained indefinitely;
  the retention horizon is an owner decision. Application log retention belongs
  to the deployment operator.
- CI pins GitHub Actions to immutable commit SHAs and runs dependency audit and
  image build steps. Repository privacy, branch protection, required checks,
  secret scanning and Dependabot configuration require owner verification.

Please avoid publishing secrets or synthetic credential examples that resemble
live deployable values.

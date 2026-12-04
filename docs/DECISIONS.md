# Design decisions

The ten decisions that most shape the code. Each names the alternative that was
rejected and the reason, and points at the file where the decision lives. This
is a summary; the tenant-identity decision has a full ADR in
[`PHASE_4_2_TENANT_IDENTITY_ADR.md`](PHASE_4_2_TENANT_IDENTITY_ADR.md).

---

## 1. Tenant identity is HMAC-signed and verified inside PostgreSQL

**Decision.** The application mints `token = HMAC-SHA256(secret, tenant_id)` and
sets both `app.tenant_id` and `app.tenant_token` on every connection. A
`SECURITY DEFINER` function reads the secret from a table the runtime role
cannot select, verifies the HMAC, and returns the tenant id only on a match.
Every RLS policy calls that function instead of reading the GUC directly. The
runtime role is `NOSUPERUSER` / `NOBYPASSRLS`.

**Alternative rejected.** Trusting `current_setting('app.tenant_id')` directly,
or relying on application-side `WHERE tenant_id = …` filters.

**Why.** A mutable GUC is forgeable by anyone who can run SQL under the shared
runtime role: set the victim's id and read their rows. That spoofing attack was
demonstrated against the legacy design and is now a permanent regression test.
Application filters protect against a forgotten `WHERE` clause, not against
arbitrary SQL.

**Evidence.** `backend/app/db/tenant_hmac.py`,
`backend/tests/test_tenant_context.py`,
`backend/tests/test_tenant_secret_guard.py`,
[`PHASE_4_2_TENANT_IDENTITY_ADR.md`](PHASE_4_2_TENANT_IDENTITY_ADR.md).

---

## 2. Shared schema with row-level security, not a database per tenant

**Decision.** All tenants share one schema; isolation is enforced by RLS
policies keyed on the verified tenant context. A per-tenant database or schema
is treated as the right choice for a high-assurance tenant, not the default.

**Alternative rejected.** One database or schema per tenant.

**Why.** Per-tenant databases give the strongest blast-radius containment, but
they multiply migrations, connection routing, backup and onboarding work. For a
pilot with a small number of tenants, shared-schema RLS plus a non-bypass role
gives a defensible boundary at a fraction of the operational cost. The ADR keeps
the stronger option open.

**Evidence.** `backend/alembic/versions` (RLS policies),
`backend/tests/test_rls_integration.py`,
`backend/tests/test_ai_tenant_isolation.py`.

---

## 3. Production configuration fails closed

**Decision.** A missing secret, an unverified signature, a non-finite score, an
unanswerable question or the public development tenant key is a refusal. The
development key is rejected at migration, at startup and in preflight.

**Alternative rejected.** Permissive defaults so a misconfigured deployment
still starts.

**Why.** A service that boots with a publicly known key looks healthy while
offering no isolation. Refusing to start turns a silent security failure into an
obvious operational one. The cost is a louder first-run experience, which is the
correct trade for a system holding customer data.

**Evidence.** `backend/app/core/config.py` (guardrail validation),
`backend/tests/test_production_template_boot.py`,
`backend/tests/test_tenant_secret_guard.py`.

---

## 4. Argon2id, with bcrypt rows upgraded on login

**Decision.** New passwords are hashed with Argon2id using OWASP-minimum
parameters. Existing bcrypt hashes still verify; when one is used and
`PASSWORD_REHASH_ON_LOGIN` is enabled, it is rehashed to Argon2id and stored.

**Alternative rejected.** Keeping bcrypt, or forcing every user through a
password reset.

**Why.** Argon2id is the current recommendation and resists GPU cracking better
than bcrypt. A forced reset is hostile to users and creates a support burden; an
offline rehash is impossible because the plaintext is not stored. Upgrade on
successful login migrates the population without either problem.

**Evidence.** `backend/app/core/security.py`,
`backend/app/services/authentication.py` (rehash on login).

---

## 5. Approval → resume is a transactional outbox

**Decision.** An approval decision and a `resume_dispatches` row are committed
in the same transaction. A worker claims claimable rows with
`FOR UPDATE SKIP LOCKED`, holds a lease, and records completion. Failures move
to `RETRY` with bounded backoff, then `FAILED`. A unique key
`resume:<approval_id>:<turn_index>` collapses duplicate submissions to one row;
`executed_at` on the approval is the replay guard for the action itself.

**Alternative rejected.** Resuming the graph inline in the approval request, or
using an in-memory queue.

**Why.** A crash between "the decision is committed" and "the graph has resumed"
must not lose the action, and a retry must not perform it twice. Committing the
decision and the intent to resume together makes the database the queue; the
lease makes a crashed worker recoverable; the idempotency key and the replay
guard make retries safe.

**Evidence.** `backend/app/models/resume_dispatch.py`,
`backend/app/services/resume_dispatcher.py`,
`backend/app/services/approvals.py`,
`backend/tests/test_approvals.py`, `backend/tests/test_outbox_retention.py`.

---

## 6. Retention scrubs content and keeps the row

**Decision.** When content passes its retention window, message and approval
content is replaced with `[REDACTED]` and the row is marked `scrubbed_at`.
Audit rows survive. A second run is a no-op. Scrubbing runs per tenant under the
verified tenant context.

**Alternative rejected.** Deleting whole rows, or retaining content
indefinitely.

**Why.** Deleting the row destroys the audit trail the system exists to keep.
Retaining content forever turns a compliance control into a liability. Scrubbing
separates the two: the fact and metadata remain, the personal content does not.
The idempotency marker makes repeated runs safe.

**Evidence.** `backend/app/services/retention.py` (`REDACTION_MARKER`,
`_scrub_content_tenant`, `scrubbed_at`),
`backend/alembic/versions/2f3b4c5d6e7a_g22_content_scrub_markers.py`,
`backend/tests/test_g22_content_scrub.py`.

---

## 7. Audit-details scrub is dry-run by default

**Decision.** Scrubbing free-text audit details requires
`AUDIT_DETAILS_SCRUB_ENABLED=true`, refuses when `LEGAL_HOLD=true`, and prints a
dry-run report unless explicitly told to apply. The allowlist of fields to scrub
is explicit.

**Alternative rejected.** Scrubbing audit details automatically as part of the
normal retention run.

**Why.** Audit details are the record of who did what. A field-level scrub is
irreversible and can remove evidence needed for an investigation. Requiring two
deliberate signals — an enable flag and a non-hold state — keeps the destructive
path opt-in, and the dry run lets an operator see the blast radius first.

**Evidence.** `backend/app/services/retention.py`
(`scrub_audit_details`), [`AUDIT_DETAILS_SCRUB.md`](AUDIT_DETAILS_SCRUB.md),
`backend/tests/test_g22_content_scrub.py`.

---

## 8. One retention runner, coordinated by a PostgreSQL advisory lock

**Decision.** The retention worker takes a session-level
`pg_try_advisory_lock` for the whole run. A worker that cannot acquire it exits
as a no-op. The service supports one-shot and loop mode, with jitter and a clean
`SIGTERM` exit.

**Alternative rejected.** An external scheduler lock, or letting concurrent
workers race and rely on idempotency alone.

**Why.** The database is already a required dependency and the lock is
transaction-safe across processes and hosts. Racing workers would still be
correct under idempotency, but they waste work and make timing and metrics
harder to reason about. A no-op on lock contention is easy to observe and test.

**Evidence.** `backend/app/services/retention.py` (`LOCK_KEY`,
`_advisory_lock`), `backend/tests/test_retention.py`.

---

## 9. Speech providers sit behind OpenAI-compatible adapters

**Decision.** STT and TTS use adapters that speak `/v1/audio/transcriptions` and
`/v1/audio/speech`. Any compatible endpoint can be configured; the default
deployment has speech disabled.

**Alternative rejected.** A vendor SDK per provider, or shipping with a hosted
provider wired in by default.

**Why.** A contact centre may need on-premises speech for data-residency or cost
reasons, and the provider landscape is still moving. A narrow HTTP contract
keeps the application independent of a vendor and lets the operator evaluate
candidates with the same harness. The cost is that provider-specific features
are not exposed, which is acceptable for the pilot scope.

**Evidence.** `backend/app/voice/providers.py`,
`ops/voice-evidence/provider_eval/`,
[`closure/E1_PROVIDER_SELECTION.md`](closure/E1_PROVIDER_SELECTION.md).

---

## 10. Voice is off by default and entered with a single-use ticket

**Decision.** Voice endpoints are disabled unless explicitly configured. A
client obtains a short-lived, opaque ticket bound to the principal and the voice
session, and redeems it atomically once to open the WebSocket.

**Alternative rejected.** Leaving voice on by default, or authenticating the
WebSocket with the long-lived access token in the query string.

**Why.** Voice carries the most sensitive content and the highest cost, so it
should be a deliberate operator choice. A ticket in a URL is prone to leaking
through logs and history; a short TTL and atomic single-use redemption limit
replay and session hijack. Binding the ticket to the principal and session stops
one tenant's ticket opening another's stream.

**Evidence.** `backend/app/voice/ticket.py`, `backend/app/voice/session.py`,
`backend/tests/test_voice_security.py`.

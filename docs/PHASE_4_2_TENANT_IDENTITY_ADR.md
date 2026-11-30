# ADR — Tenant Identity Authenticity for PostgreSQL RLS

**Status:** Implemented (P4.2.7) — integrated into application + database paths and validated by isolated-DB full regression. See "Implementation status (P4.2.7)" below.
**Phase:** 4.2.6
**Date:** 2026-11-29
**Decision owner:** Principal Architecture / Security

---

## Context

Helix-CX enforces multi-tenant isolation with PostgreSQL Row-Level Security (RLS) on
both business tables and LangGraph checkpoint tables. The current design derives the
tenant identity from a **mutable session GUC** that the application sets on every
connection:

| Data domain | RLS predicate | Tenant source |
|---|---|---|
| Business tables (`customers`, `conversations`, `approvals`, `support_cases`, `document_chunks`, `users`, `audit_events`, `interactions`, `refresh_tokens`, `documents`) | `tenant_id = app.current_tenant_id()` | `app.tenant_id` GUC, read by `app.current_tenant_id()` |
| Checkpoint tables (`checkpoints`, `checkpoint_writes`, `checkpoint_blobs`) | `thread_id LIKE 'agent-' \|\| current_setting('app.current_tenant_id', true) \|\| '-%'` | `app.current_tenant_id` GUC |

Inspected live definitions (helix-pg, `helix`):

```sql
-- app.current_tenant_id(): SECURITY INVOKER, STABLE, owner=postgres
SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid;

-- business policy (every table)
USING (tenant_id = app.current_tenant_id()) WITH CHECK (tenant_id = app.current_tenant_id());

-- checkpoint policy (every checkpoint table)
USING (thread_id ~~ ('agent-' || current_setting('app.current_tenant_id', true) || '-%'))
```

Both are **plain custom GUCs**. Any database role that can run SQL can execute
`set_config('app.tenant_id', '<victim>', false)` and thereby change its own tenant
identity. `TenantScopedCheckpointSaver` (thread-prefix validation) and
`execution_config` (stripping caller-supplied config keys) are **application-layer**
controls; they do not constrain arbitrary SQL.

### Verified vulnerability

`tests/agents/test_pg_checkpoint.py::test_pg_checkpoint_rls_guc_spoofable_by_same_role`
demonstrates on real PostgreSQL that the non-superuser runtime role
(`helix_runtime_test`) can set `app.current_tenant_id` to another tenant and read that
tenant's checkpoint row. The same technique applies to `app.tenant_id` on business
tables (confirmed again in the isolated proof below).

**Conclusion:** The current GUC-based RLS is **not** an independent database security
boundary against arbitrary SQL execution under the shared runtime role. It is
effective only as defense-in-depth when tenant context is set exclusively by trusted
application code and arbitrary SQL is never exposed to that role.

---

## Threat Model

| Threat | Current design | Required for production |
|---|---|---|
| Accidental cross-tenant access (app forgot a `tenant_id` filter) | Mitigated by RLS (fail-closed when GUC empty) | Same |
| Malicious *application user* (API-only, no SQL) | Application auth (`Principal` from token) + RLS | Same; app auth is the trust boundary here |
| **SQL injection / arbitrary SQL under shared runtime role** | **NOT mitigated** — attacker sets victim GUC and reads/writes victim rows | Must be mitigated by an independently enforceable boundary |
| Compromised application process (holds config secret) | Out of scope for DB-layer RLS | Document as compromise of the trusted data-access boundary |
| Privileged DB operator / superuser | NOT mitigated (`BYPASSRLS`) | Accept as out-of-scope; audit + least privilege |

The critical scenario is **arbitrary SQL under the shared runtime role**. A mutable GUC
must never be described as an unforgeable tenant identity.

---

## Alternatives Evaluated

### Option 1 — Tenant-specific PostgreSQL identities
- Dedicated login role per tenant; RLS keyed on `current_user`/`SESSION_USER` instead of a GUC.
- **Strength:** identity is the authenticated DB principal; `SET ROLE` can be revoked; genuinely unforgeable by SQL.
- **Weakness:** provisioning N roles, N pools (or careful `SET SESSION AUTHORIZATION`), credential rotation, onboarding/offloading, and connection-pool per-tenant routing. A shared login that is merely a *member* of all tenant roles is **not** equivalent and must not be presented as such.
- **Fit:** Strongest boundary, but a large infrastructure/ops change not safely deliverable in this iteration.

### Option 2 — Trusted database access broker
- Isolated service authenticates callers, resolves tenant from trusted credentials, exposes only typed operations, owns privileged checkpoint access, audits every operation.
- **Strength:** no arbitrary SQL reaches the DB role; broker can hold a restricted credential set.
- **Weakness:** new service, network boundary, broker credential protection, latency, and redesign of checkpoint access paths; must preserve interrupt/resume durability and restart recovery.
- **Fit:** Excellent strategic target; too large for this targeted phase without redesigning the completed orchestration.

### Option 3 — Tenant-isolated database / schema architecture
- Separate database or schema per tenant; checkpoint stores partitioned by tenant.
- **Strength:** strongest blast-radius containment; no shared GUC.
- **Weakness:** operational burden, cross-tenant reporting complexity, migration tooling, connection routing.
- **Fit:** Viable for high-value tenants; not a drop-in for the current shared schema.

### Option 4 (selected near-term) — Cryptographically authenticated tenant context verified by a SECURITY DEFINER function
- App mints `token = HMAC-SHA256(secret, tenant_id)` from a secret held only by the app.
- App sets BOTH `app.tenant_id` and `app.tenant_token` on the connection.
- A `SECURITY DEFINER` function (owned by postgres, no EXECUTE escalation, secret stored in a table with **no grant** to runtime) verifies the token and returns the tenant id only on a valid match; otherwise `NULL`.
- All RLS policies use this verification function instead of raw `current_setting`.
- Attacker with arbitrary SQL can set `app.tenant_id` to a victim but cannot mint a valid `app.tenant_token` (cannot read the secret, cannot forge HMAC, cannot replace the definer function) → verification returns `NULL` → no rows.

---

## Decision

**Adopt Option 4 as the near-term enforceable boundary, with Option 1 or 2 as the
strategic target for high-assurance tenants.**

Rationale: it is the only evaluated design that withstands the critical scenario
(arbitrary SQL under the shared runtime role) *without* a new service or per-tenant
database provisioning, and it was empirically proven in an isolated PostgreSQL
database (see Evidence).

### Proven in isolated DB (`helix_adr_test`, dropped after test)

Non-superuser `helix_runtime_test` role; secret in `app_auth.tenant_secret` (no grants);
`SECURITY DEFINER` `app_auth.secure_tenant_id()` using `public.hmac`:

| Check | Result |
|---|---|
| Legacy raw-GUC design: spoofing reads another tenant's rows | **SPOOFABLE (confirmed)** |
| Secure design: set victim `tenant_id` + garbage token → 0 rows | **BLOCKED** |
| Secure design: victim `tenant_id` + token minted for own tenant → 0 rows | **BLOCKED** |
| Secure design: legit tenant + matching token → sees only own rows | **PASS** |
| Runtime role cannot read the secret table | **PASS** |
| Runtime role cannot replace the SECURITY DEFINER function | **PASS** |

### Security guarantees (if fully rolled out)
- Protects against: accidental cross-tenant access, malicious API users, and **SQL injection / arbitrary SQL under the shared runtime role**.
- Does **not** protect against: a fully compromised application process that holds the HMAC secret, or superusers/role members with `BYPASSRLS`. These are documented as compromise of the trusted data-access boundary and privileged-operator out-of-scope, respectively.

---

## Migration Path (required before production rollout)

1. Provision the HMAC secret in a restricted store (app config secret + DB `app_auth.tenant_secret`, no runtime grants). Enforce `pgcrypto`.
2. Create `app_auth.secure_tenant_id()` as `SECURITY DEFINER`, `STABLE`, locked `search_path`, owned by a migration/admin role. Revoke unnecessary EXECUTE.
3. Replace all business-table policies `tenant_id = app.current_tenant_id()` with `tenant_id = app_auth.secure_tenant_id()`.
4. Replace checkpoint policies with `thread_id LIKE 'agent-' || app_auth.secure_tenant_id()::text || '-%'`.
5. Mint `app.tenant_token` in `set_tenant_context()` (SQLAlchemy path) and in the checkpoint pool configure/check callback, from the same secret. Set `app.tenant_id` and `app.tenant_token` atomically on every connection.
6. Add startup assertion that the secret exists and the verify function is owned by the admin role with correct ACLs.
7. Run the full PG + SQLite + security suites; retain the spoofing attack tests as permanent regression gates.
8. Only after all of the above pass, flip production to the secure policies. Do not leave legacy policies active as a fallback.

**Rollout status: BLOCKED.** Steps 1–8 require coordinated schema migration + app token minting + secret management that cannot be safely applied to the shared development DB in this iteration. The boundary is proven, not deployed.

---

## Operational Trade-offs
- One shared secret must be synchronized between app config and DB secret table; rotation requires a coordinated update.
- Every SQLAlchemy session and checkpoint connection must set two GUCs; missed paths fail closed (verification returns `NULL`) — acceptable and desirable.
- Slight per-query HMAC cost (STABLE function; negligible relative to query latency).

## Residual Risks
- **Not deployed** — current production path remains spoofable until the migration path is completed.
- Compromised app process can mint tokens (trusted boundary compromise).
- Superuser/role members with BYPASSRLS remain out of scope.
- Migration/broker/tenant-identity strategic options are not implemented.

---

## Implementation status (P4.2.7)

The selected HMAC-verified architecture has been integrated into the real application and database paths:

| Migration path step (see above) | Status | Evidence |
|---|---|---|
| 1. Provision HMAC secret (app config + restricted DB table) | DONE | `app/db/tenant_hmac.py`, `TENANT_CONTEXT_HMAC_SECRET` config guard, migration `f4d2a1e6b3c8` |
| 2. SECURITY DEFINER verifier, locked search_path, admin ownership | DONE | migration creates `app.current_tenant_id()` verifier; startup validator checks secdef/owner/search_path |
| 3. Business-table policies use verifier | DONE | function name unchanged; all 10 business policies now route through HMAC verification |
| 4. Checkpoint-table policies use verifier | DONE | migration rewrites all 3 checkpoint policies from raw `current_setting` to the verifier |
| 5. Mint token in SQLAlchemy + checkpoint pool paths | DONE | `set_tenant_context` sets id+token; checkpoint pool configure/check sets both |
| 6. Startup assertion of mechanism + secret alignment | DONE | `validate_tenant_context_mechanism()` wired into production startup |
| 7. Full PG + SQLite + security suites | DONE | PG isolated DB 697 passed; SQLite 647 passed; HMAC integration 6/6 |
| 8. Flip production to secure policies, remove legacy fallback | PARTIAL | code and migration are secure; legacy GUC still set on checkpoint pool for transitional compatibility with un-migrated DBs (expiry: remove after all environments run migration `f4d2a1e6b3c8`). Production deployment/migration is an operator action and was NOT performed here. |

**Deployed-status caveat:** this repository change integrates and proves the boundary; applying the migration to a given environment (including production) remains an operator action. No commit/push/deploy was performed in this phase.

# Project overview

**Helix-CX — Arabic Enterprise Contact Centre AI Platform.** A bilingual
assistant for contact-centre agents, built to run on infrastructure the operator
owns. Current state: engineering release candidate `v0.1.0-rc2`, not deployed.
This page is a one-page orientation; the dated evidence is in
[`closure/evidence.md`](closure/evidence.md) and the live status is CI.

## The problem

An agent handling an Egyptian or Gulf customer works across dialectal Arabic,
Modern Standard Arabic and English, often in the same conversation. The
procedures they need are in documents, not in the model. Two failures matter
more than a slow answer:

1. **A confident wrong answer.** A fluent reply that retrieval does not support
   is worse than "I cannot find this."
2. **An action taken without authority.** A refund, a CRM change or a disclosure
   must have a named human decision behind it.

Two further constraints apply to any contact-centre deployment: tenant data must
be isolated in the database, not only in application code, and the operator must
be able to say what was kept, for how long, and why.

## Architecture

A single FastAPI service exposes the agent UI, the JSON API and the voice
WebSocket. A LangGraph supervisor plans each turn and delegates to bounded
specialists — knowledge, CRM, customer support, escalation. Retrieval runs
against PostgreSQL with `pgvector`; answers carry their source passages and pass
an answerability gate. Consequential actions go through a database-bound
approval; the approval decision and the graph-resume event are written to a
durable outbox in one transaction and claimed by a worker with
`FOR UPDATE SKIP LOCKED` and a lease.

Tenant identity is not a request parameter. The application mints an
HMAC-signed tenant context; a `SECURITY DEFINER` function verifies it inside
PostgreSQL before row-level security returns a row. The runtime role is
`NOSUPERUSER` / `NOBYPASSRLS`.

The deployment topology (reverse proxy, containers, internal/egress networks,
secret injection) is documented in [`DEPLOYMENT.md`](DEPLOYMENT.md) and is a
reference design, not a live deployment.

## What was built

| Area | What exists | Where |
|---|---|---|
| API and configuration | FastAPI, async SQLAlchemy 2.0, Pydantic v2 settings with fail-closed production guards | `backend/app/api`, `backend/app/core/config.py` |
| Tenant isolation | RLS policies, HMAC tenant context, `SECURITY DEFINER` verifier, startup validation | `backend/app/db`, `backend/alembic/versions` |
| Retrieval | Extraction, chunking, embeddings, hybrid retrieval, citations, answerability gate | `backend/app/services` |
| Agents | LangGraph supervisor, specialist graph, durable checkpoints | `backend/app/agents` |
| Approvals and outbox | Durable approval decisions, idempotent resume dispatch with lease and retry | `backend/app/services/resume_dispatcher.py`, `backend/app/models/resume_dispatch.py` |
| Data lifecycle | Tenant-scoped retention, content scrub with `[REDACTED]`, `LEGAL_HOLD`, audit-details scrub (dry-run default) | `backend/app/services/retention.py` |
| Voice | WebSocket session, single-use tickets, barge-in, OpenAI-compatible STT/TTS adapters | `backend/app/voice`, `backend/app/services` |
| Web surface | Jinja2 + HTMX, bilingual RTL/LTR, CSP with nonces | `backend/app/web.py`, `backend/templates` |
| Operations | Prometheus metrics, OpenTelemetry traces, structured redacted logs, circuit breakers | `backend/app/observability`, `backend/app/resilience`, `backend/app/core` |
| Supply chain | Pinned actions, frozen lockfile, CycloneDX SBOM, enforcing pip-audit allowlist | `.github/workflows/ci.yml`, `security/` |

Eighteen Alembic revisions form one chain; the current head is whatever
`alembic heads` prints, and CI asserts there is exactly one.

## What was verified, and how

| Claim | How it was checked | Record |
|---|---|---|
| The suite passes on real PostgreSQL and Redis | `pytest -q` in CI against PostgreSQL 16 + `pgvector` and Redis, with `MAX_TEST_SKIPS=11` | CI; dated count in [`closure/TEST_COUNTS.md`](closure/TEST_COUNTS.md) — 1087 passed, 11 skipped at `ff709bd` |
| The schema migrates from empty | `alembic upgrade head` on a fresh service database, then a single-head assertion | CI `verify` job |
| Cross-tenant reads are blocked under a non-superuser role | HMAC and RLS integration suites, including spoofing attempts | `backend/tests/test_tenant_context.py`, `test_rls_integration.py`, `test_tenant_secret_guard.py` |
| A production-shaped configuration actually boots | Stub-provider compose stack reaches `Application startup complete`; `/api/v1/health` returns OK | CI `smoke` job |
| The API can reach a provider while the retention worker cannot | Compose network-isolation probe across `ecc-network` and `ecc-egress` | CI `smoke` job |
| Dependencies carry no unlisted advisory | CycloneDX SBOM plus an enforcing `pip-audit` allowlist | CI artifacts `sbom-audit-<sha>` |
| No secret is committed | `gitleaks` over the working tree and full history (67 commits, no leaks at the last recorded run) | [`closure/evidence.md`](closure/evidence.md) — recorded manual step, not a CI job |
| A fresh clone installs and runs | Clean-room clone of the exact `v0.1.0-rc2` commit through the D4 release checks | [`closure/evidence.md`](closure/evidence.md); the earlier rc1 run exposed a port-coupled fixture, fixed in R8.1 |
| The chosen speech stack runs and is measured (synthetic) | Speaches + `Systran/faster-whisper-small` STT and Piper `ar_JO-clartts-medium` TTS, full harness on CPU | [`closure/evidence.md`](closure/evidence.md) §R10-F: 60/60 round-trip, CER 0.0907/0.2094/0.1423, p95 10.3 s @ n=2, 41.2 s @ n=8, GPU NOT MEASURED |

Automated browser and accessibility checks also run in the suite. They do not
substitute for the human screen-reader review below.

## What is intentionally still open, and why

| Gate | Why it is open | Who closes it |
|---|---|---|
| E1 — speech provider | The stack is measured (R10-F) but not accepted: the owner has not set thresholds or accepted the GPL-3.0 engine position, and the real-time/GPU path is unmeasured. Synthetic audio is not real-world accuracy. | Owner sets thresholds and licence position, then signs the E1 pack in [`../PLAN.md`](../PLAN.md) R11-D |
| E2 — screen-reader review | Automated accessibility checks cannot sign off a human workflow. The 18-workflow checklist has not been executed by a person. | A named accessibility reviewer |
| E3 — infrastructure | No production environment, TLS certificate, secret store or monitoring target has been provisioned. The runbook is a procedure, not a result. | The infrastructure operator |
| E4 — restore rehearsal | A production-equivalent backup target and RPO/RTO have not been agreed, so a meaningful rehearsal cannot be run. | The operator, with the service owner |
| Independent security assessment | No external assessor has been engaged. The preparation pack defines scope and test cases; it is not an audit. | An external vendor, authorised by the owner |
| Owner authorization | The approval register is intentionally empty. No name, signature or date has been invented. | The owner |

Two policy inputs also remain with the owner and change the retention
configuration rather than the code: the audit-retention horizon (G18) and the
operator log-retention policy (G19).

The full gate list and decision record are in
[`PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](PHASE_13_FINAL_RELEASE_GOVERNANCE.md)
and [`closure/evidence.md`](closure/evidence.md).

## Reading order

1. [`../AGENTS.md`](../AGENTS.md) — current status, rules, activity log.
2. [`../PLAN.md`](../PLAN.md) — the only active execution plan.
3. [`../README.md`](../README.md) — what it is and its honest status.
4. [`DECISIONS.md`](DECISIONS.md) — the choices behind the code.
5. [`closure/evidence.md`](closure/evidence.md) — commands and pasted results.
6. [`PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](PHASE_13_FINAL_RELEASE_GOVERNANCE.md)
   — gates and the approval register.
7. [`PHASE_8_OPERATIONS_RUNBOOK.md`](PHASE_8_OPERATIONS_RUNBOOK.md) — how to
   operate it.

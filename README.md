<div align="center">

<img src="https://raw.githubusercontent.com/Hatemshalaby15071979/Helix-Solutions/main/assets/helix-solutions-logo.png" alt="Helix Solutions" width="72" height="72" style="margin-bottom:0.5rem">

# Helix-CX

<p float="left">
  <strong>Arabic Enterprise Contact Centre AI Platform</strong><br>
  <span style="font-size:0.9em;color:#93aaa0">by Helix Solutions</span>
</p>

<!-- badges:start -->

[![CI](https://github.com/Hatemshalaby15071979/Helix-CX/actions/workflows/ci.yml/badge.svg)](https://github.com/Hatemshalaby15071979/Helix-CX/actions)
![licence](https://img.shields.io/badge/licence-MIT-blue)
![python](https://img.shields.io/badge/python-3.11%2B-3776ab)
![status](https://img.shields.io/badge/status-engineering%20acceptance%20green%20%C2%B7%20production%20NO--GO-orange)

<!-- No frozen test count is printed here: it decays silently. The single dated
     source is docs/closure/TEST_COUNTS.md; CI is the live status. -->

<!-- badges:end -->

</div>

## What it is

> **AI agents:** read [`AGENTS.md`](AGENTS.md) first, then [`PLAN.md`](PLAN.md).
> `AGENTS.md` carries the current status and the activity log; `PLAN.md` is the
> only active stage plan.

Helix-CX is a bilingual Arabic/English assistant for contact-centre agents. It
searches the company's own procedures, answers with citations, asks a named
person to approve anything consequential, and keeps an audit record of what
happened. It is multi-tenant by construction and built to run on infrastructure
you own.

It is written for the Arabic that customers actually speak — Egyptian and Gulf
dialects included — not an English product with an Arabic translation layer
bolted on.

## Architecture

One FastAPI process serves the agent UI, the API and the voice WebSocket. A
LangGraph supervisor plans each turn and delegates to bounded specialists
(knowledge, CRM, customer support, escalation); retrieval runs against
PostgreSQL with `pgvector` and every answer carries the passages it came from.
Consequential actions do not execute inline: the approval decision and the
graph-resume event are committed in one transaction to a durable outbox, which a
worker claims atomically with `FOR UPDATE SKIP LOCKED` and a lease. Tenant
identity is not a request parameter — the application mints an HMAC-signed
tenant context that a `SECURITY DEFINER` database function verifies before
row-level security returns a row. Speech is optional and disabled by default;
when enabled it goes through OpenAI-compatible STT/TTS adapters.

```mermaid
flowchart LR
  U["Agent / customer<br/>browser · RTL Arabic/English"] -->|HTTPS| API["FastAPI<br/>auth · throttling · CSP"]
  API --> SUP["LangGraph supervisor<br/>knowledge · CRM · support · escalation"]
  SUP --> RET["Retrieval<br/>pgvector + citations<br/>answerability gate"]
  SUP --> APR["Approval engine<br/>durable decision + expiry"]
  APR --> OUT["Durable resume outbox<br/>idempotent key + lease claim"]
  API --> DB[("PostgreSQL 16<br/>RLS + HMAC tenant context")]
  API --> RED[("Redis<br/>sessions · throttling")]
  SUP --> LLM["Ollama-compatible<br/>chat + embeddings"]
  API -. optional .-> VOICE["STT / TTS adapters<br/>OpenAI-compatible"]
  RET --> DB
  APR --> DB
  OUT --> DB
```

The deployment view — reverse proxy, containers, networks and secret injection —
is in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md). It is a reference topology,
not a live deployment.

## What it does

- **Answers from your procedures, with citations.** Documents are ingested,
  chunked and embedded into PostgreSQL with `pgvector`; answers carry the
  passages they came from.
- **Refuses when the evidence is missing.** An answerability gate blocks a
  confident reply when retrieval does not support one. A "no answer" is a valid
  outcome, not a failure to hide.
- **Keeps a human in charge.** Consequential tool calls and outbound actions go
  through an approval workflow bound to the database, with role checks, expiry
  and a recorded decision.
- **Routes work across bounded agents.** A LangGraph supervisor plans the task
  and hands it to knowledge, CRM, customer-support or escalation specialists
  that cannot quietly exceed their remit.
- **Works in Arabic and English.** RTL Arabic interface, dialect-aware
  retrieval, and a bilingual evaluation set — including a deliberate
  cross-lingual over-abstention finding that is recorded rather than papered
  over.
- **Can speak, when you connect a provider.** A voice WebSocket path with
  short-lived single-use tickets, barge-in and retention controls. STT and TTS
  are **disabled by default**. The OpenAI-compatible adapters
  (`VOICE_STT_PROVIDER=openai` / `VOICE_TTS_PROVIDER=openai`) support any
  endpoint that speaks `/audio/speech` and `/audio/transcriptions`.
- **Isolates tenants in the database.** PostgreSQL row-level security plus an
  HMAC-signed tenant context, enforced by a runtime role that is
  `NOSUPERUSER` / `NOBYPASSRLS` — not only application-side filters.
- **Shows supervisors what happened.** Conversation, approval and operational
  views, Prometheus metrics and OpenTelemetry traces.

## Key engineering decisions

These are the choices that shaped the code. Each one names what was rejected
and why; the full record is in [`docs/DECISIONS.md`](docs/DECISIONS.md).

| Decision | Rejected alternative | Why |
|---|---|---|
| **Tenant identity is HMAC-signed and verified inside PostgreSQL.** The app sets `app.tenant_id` and `app.tenant_token`; a `SECURITY DEFINER` function returns the tenant only if the HMAC matches. | Trusting a plain `current_setting('app.tenant_id')` GUC, or application-only `WHERE tenant_id = …` filters. | A mutable GUC is forgeable by anyone who can run SQL under the shared runtime role. The spoofing attack is a permanent regression test, and the runtime role is `NOBYPASSRLS`. |
| **Production configuration fails closed.** Missing secrets, an unverified signature, an unanswerable question or a non-finite score is a refusal. The public development tenant key is rejected at migration, startup and preflight. | A permissive default so a misconfigured deployment still boots. | A service that starts with a known key is worse than one that refuses to start. |
| **Passwords are Argon2id; legacy bcrypt rows upgrade on login.** | Keeping bcrypt, or a one-off offline rehash. | Argon2id is the current OWASP recommendation; upgrade-on-login migrates real users without locking anyone out or shipping a migration that cannot know the plaintext. |
| **Approval → resume is a transactional outbox with an idempotency key.** The decision and the dispatch row commit together; workers claim with `FOR UPDATE SKIP LOCKED` and a lease. | Resuming the graph inline after the HTTP approval, or an in-memory queue. | A crash between "approved" and "resumed" must not lose the action or run it twice. The unique key makes duplicate submissions collapse to one row. |
| **Retention scrubs content and keeps rows.** Old message/approval content is replaced with `[REDACTED]` and marked `scrubbed_at`; audit rows survive. `LEGAL_HOLD` refuses every delete and scrub. | Deleting whole rows, or leaving content forever. | Deleting destroys the audit trail; keeping it forever creates a data-protection liability. Scrubbing is idempotent and tenant-scoped. |

## Verification story

The gate is a command, not a sentence. CI runs on every push to `main` and on
pull requests:

- **Lock and lint** — `uv lock --check`, frozen install, an import guard for
  undeclared dependencies, `ruff check`, `ruff format --check`, and a
  baseline-scoped `mypy app`.
- **Schema** — `alembic upgrade head` against a fresh PostgreSQL 16 + `pgvector`
  service, then an assertion that there is exactly one Alembic head.
- **Tests** — the full `pytest -q` suite against real PostgreSQL and Redis, with
  a skip ceiling (`MAX_TEST_SKIPS=11`) that may only go down.
- **Build** — `docker build` of the backend image.
- **Supply chain** — a CycloneDX SBOM is generated and uploaded, and an
  enforcing `pip-audit` allowlist fails the build on an unlisted advisory or an
  expired entry.
- **Production boot** — a second job starts the stub-provider compose stack,
  waits for `Application startup complete`, checks `/api/v1/health`, and proves
  egress isolation: the API reaches the provider stub, the retention worker does
  not.

Beyond CI, and recorded with commands and output in
[`docs/closure/evidence.md`](docs/closure/evidence.md):

- **Secret scanning** — `gitleaks` over the working tree and full history
  (67 commits, no leaks at the last recorded run). This is a recorded manual
  step, not a CI job; the allowlist names exact synthetic values, never a
  blanket ignore.
- **Clean-room** — the `v0.1.0-rc2` tag is created only after a fresh clone of
  the exact commit is installed and run through the D4 release checks. The
  earlier `v0.1.0-rc1` run surfaced a test fixture that hard-coded a database
  port; the fixture now derives host and port from the test DSN (`R8.1`). The
  current suite count is measured, not remembered.
- **Dated suite counts** — the single source is
  [`docs/closure/TEST_COUNTS.md`](docs/closure/TEST_COUNTS.md). It is updated
  from a measured run and carries the commit SHA; CI is the live status.

A green suite is engineering evidence. It is not a deployment authorisation.

## Production status

Engineering release candidate with a documented production gate process; self-assessed; NOT deployed; independent sign-offs open.

**Gate vocabulary (R12).** A gate is **OPEN** (nothing done), **SELF-ASSESSED**
(done by the agents with pasted evidence, not independent), or
**INDEPENDENTLY_SIGNED** (a third-party human signed it). An agent may set
`SELF-ASSESSED`; only the outside party may set `INDEPENDENTLY_SIGNED`.

**What may be claimed today: Tier 0 (portfolio and demo) with synthetic data.**
Tier 1 (closed friendly pilot) is **NOT AVAILABLE**: runtime login fails under
the least-privilege database role (N12), and the required self-assessments and
owner acceptance are incomplete. Tier 2
(commercial use in Egypt or the Gulf) requires real legal, security and
accessibility sign-offs and cannot be reached by simulation.

**Latest measured speech state (R12-I, 2026-12-06):** the unpatched pinned
Speaches stack failed all Arabic TTS requests (0 of 180; N8), so CER is
undefined. Earlier CER and latency measurements came from a hand-patched
container and are not reproducible from the pinned image. Speaches (MIT) +
`Systran/faster-whisper-small` STT and Piper `ar_JO-clartts-medium` TTS through
Speaches (voice CC-BY-4.0; engine GPL-3.0, N6). **GPU was not measured (N7).**
E1 is **OPEN** pending a reproducible image and the owner's licence decision.
The assisted-voice pilot tier and the real-time target are defined in
[`PLAN.md`](PLAN.md) §3 (D5–D7).

**CI is green on the latest verification head**
(`02788f50d7931fe077ec3f8c4200a9c94699bbfa`, run `47709199616`; 1169 passed,
11 skipped, 0 failed). Later documentation-only commits have their own green CI
runs. N12 still blocks runtime acceptance. **Owner-owned items and independent
security assessment: open. Verdict: NO-GO.**

| Gate | State | What closes it |
|---|---|---|
| Engineering acceptance | **GREEN on `02788f50d7931fe077ec3f8c4200a9c94699bbfa`** | Run `47709199616` succeeded (both jobs) on the R13-C sign-out commit |
| E1 — speech provider | **OPEN** | N8 reproducible image and owner acceptance of the N6 licence position are pending |
| E2 — accessibility | **OPEN** | R12-D owner-run Orca self-test → SELF-ASSESSED; a named human reviewer → INDEPENDENTLY_SIGNED |
| E3 — infrastructure | **OPEN** | Argon2 clears 50 ms on the development host only; pilot-host measurement and §15 NOT RUN items remain. R13-V found N12 |
| E4 — restore rehearsal | **SELF-ASSESSED** | Unmodified script passes on a toy-scale, same-host restore (RTO 11 s; RPO not measured); production-equivalent rehearsal and operator sign-off remain |
| Independent security assessment | **OPEN** | External assessment not done; N12–N15 remain in the R13-V record |
| G18 — audit horizon | **OPEN** | Provisional 365-day online-then-archive policy recorded; owner confirmation after local legal advice → INDEPENDENTLY_SIGNED |
| G19 — operator log policy | **OPEN** | Provisional 30-day, named-operator, redaction-on policy recorded; owner confirmation after local legal advice → INDEPENDENTLY_SIGNED |
| Owner authorization | **OPEN** | A named, signed approval in the register. It is intentionally empty |

The governing record is
[`docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md).
The approval register is empty on purpose. This repository does not claim
production authorisation, and it does not claim to be independently audited.

## Quick start (development)

You need Python 3.11+, PostgreSQL with `pgvector`, Redis, and an
Ollama-compatible endpoint for chat and embeddings (the default models are named
in `backend/.env.example`). Voice is optional and off by default.

```bash
cd backend
uv sync --frozen --extra dev --python 3.11   # the single supported bootstrap

cp .env.example .env
# Fill DATABASE_URL and REDIS_URL, then generate the secrets:
#   SECRET_KEY            python3 -c "import secrets; print(secrets.token_urlsafe(48))"
#   TENANT_CONTEXT_HMAC_SECRET   openssl rand -hex 32
#   THROTTLE_ACCOUNT_KEY_SECRET  python3 -c "import secrets; print(secrets.token_urlsafe(48))"

docker compose up -d db redis      # or point DATABASE_URL/REDIS_URL at your own services
alembic upgrade head
uvicorn app.main:app --reload
```

The full bootstrap, the Python-3.11 requirement and the drift checks are in
[`docs/DEV_SETUP.md`](docs/DEV_SETUP.md); run `scripts/dev_check.sh` to confirm
the environment before you start.

Open `http://127.0.0.1:8000`. The interactive API docs are at `/docs`; liveness
is `/api/v1/health`.

Tests need their own migrated database and Redis, and the full suite must start
from a fresh database (two legacy tests drop and recreate tables on the shared
test URL). The exact CI-equivalent commands are recorded in
[`docs/closure/evidence.md`](docs/closure/evidence.md) and
[`docs/PHASE_8_OPERATIONS_RUNBOOK.md`](docs/PHASE_8_OPERATIONS_RUNBOOK.md).

```bash
cd backend
pytest -q
```

## How it is built

| Layer | What is used |
|---|---|
| API | FastAPI, async SQLAlchemy 2.0, Pydantic v2 |
| Data | PostgreSQL 16 + `pgvector`, Alembic migrations, Redis |
| Agents | LangGraph supervisor with knowledge, CRM, support and escalation specialists; durable checkpoints |
| Retrieval | Document extraction, chunking, embeddings, hybrid retrieval, citation and answerability gates |
| Web | Jinja2 templates and HTMX, bilingual RTL/LTR, CSP with nonces |
| Providers | Ollama-compatible chat/embedding endpoint by default; STT/TTS adapters when configured |
| Operations | Prometheus metrics, OpenTelemetry traces, structured redacted logs, circuit breakers, fail-closed throttling |

Deeper design notes live in
[`docs/PHASE_4_AGENT_ARCHITECTURE.md`](docs/PHASE_4_AGENT_ARCHITECTURE.md),
[`docs/PHASE_5_VOICE_ARCHITECTURE.md`](docs/PHASE_5_VOICE_ARCHITECTURE.md) and
[`docs/PHASE_6_FRONTEND_ARCHITECTURE.md`](docs/PHASE_6_FRONTEND_ARCHITECTURE.md).

## Security model

- **Tenant identity is derived, not supplied.** The client cannot choose its
  tenant; the database verifies an HMAC-signed context before RLS policies are
  allowed to return a row.
- **Fail closed.** A missing secret, an unverified signature, an unanswerable
  question or a non-finite score is a refusal, never a silent default. The
  public development tenant key is rejected at migration, startup and preflight.
- **Approvals are durable.** A decision is persisted with its requester,
  approver, expiry and outcome; expired, rejected or cancelled approvals cannot
  execute.
- **Untrusted input is treated as untrusted.** Prompt-injection scanning,
  retrieval-poisoning checks, output guarding and cross-tenant canaries are part
  of the test suite, not an afterthought.
- **Secrets stay out of the repository.** Gitleaks scans history and the working
  tree; its allowlist names exact synthetic values and paths, never a blanket
  ignore.

The governing rules are in [`CONSTITUTION.md`](CONSTITUTION.md) and
[`docs/GOVERNANCE.md`](docs/GOVERNANCE.md). Operational detail is in
[`docs/SECURITY_HARDENING.md`](docs/SECURITY_HARDENING.md); the threat model is
in [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md).

## Repository map

```
backend/            FastAPI application, agents, migrations, tests
  app/              API, agents, services, models, voice, web surface
  alembic/          Migration chain
  tests/            PostgreSQL, Redis, browser and security suites
docs/               Architecture, acceptance, operations and closure records
  closure/          Dated evidence, plans, test counts, gate preparation packs
  archive/          Historical documents; never authoritative
ops/                Reverse-proxy examples and voice evidence fixtures
  voice-evidence/   Live acceptance scripts and the provider-evaluation kit
scripts/            Preflight, tenant-secret rotation, restore rehearsal, agent preflight
CONSTITUTION.md     The rules this repository is held to
AGENTS.md           Agent entry point, current status, activity log
PLAN.md             The only active execution plan
```

[`backend/REPO_STRUCTURE.md`](backend/REPO_STRUCTURE.md) is the detailed file
and data-model reference.

## Documentation

| Document | What it answers |
|---|---|
| [`docs/PROJECT_OVERVIEW.md`](docs/PROJECT_OVERVIEW.md) | One-page overview: problem, architecture, what was built, what was verified, what is open |
| [`AGENTS.md`](AGENTS.md) | Agent entry point: current status, rules, documentation map, activity log |
| [`PLAN.md`](PLAN.md) | The only active execution plan: stages, owners, commands, gates |
| [`docs/DECISIONS.md`](docs/DECISIONS.md) | The key design decisions, the alternative rejected and the reason |
| [`docs/RELEASE_NOTES_v0.1.0-rc2.md`](docs/RELEASE_NOTES_v0.1.0-rc2.md) | What the current engineering candidate contains and does not authorize |
| [`docs/README.md`](docs/README.md) | Index of every document in `docs/` |
| [`docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md) | Current release status, external gates and the empty approval register |
| [`docs/closure/evidence.md`](docs/closure/evidence.md) | Dated closure evidence, commands and results |
| [`docs/closure/TEST_COUNTS.md`](docs/closure/TEST_COUNTS.md) | The single dated source for suite counts |
| [`docs/closure/E1_PROVIDER_SELECTION.md`](docs/closure/E1_PROVIDER_SELECTION.md) | Speech-provider licence, Arabic support and evaluation framework |
| [`docs/closure/PENTEST_PACK/`](docs/closure/PENTEST_PACK/) | Scope, rules of engagement and test cases for an external assessment |
| [`docs/closure/DATA_PROTECTION_NOTES.md`](docs/closure/DATA_PROTECTION_NOTES.md) | Personal-data categories, retention controls and jurisdiction questions |
| [`docs/PHASE_8_OPERATIONS_RUNBOOK.md`](docs/PHASE_8_OPERATIONS_RUNBOOK.md) | Configuration, migrations, retention, rotation and rollback |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Deployment architecture and preflight |
| [`docs/SECURITY_HARDENING.md`](docs/SECURITY_HARDENING.md) | Security controls and their evidence |
| [`docs/PHASE_9_SCREEN_READER_CHECKLIST.md`](docs/PHASE_9_SCREEN_READER_CHECKLIST.md) | The 18-workflow human accessibility gate |
| [`docs/archive/README.md`](docs/archive/README.md) | Archive index: historical documents that must not be followed |

## What this is not

- It is **not production-authorised**. Do not deploy it on the strength of a
  green suite alone.
- It is **not a hosted service**. There is no cloud account, no vendor lock-in
  in the default path, and no data sent to a provider unless you configure one.
- It is **not a replacement for your procedures or your approval policy**. It
  retrieves and applies them; a human still owns the decision.
- It is **not an Arabic skin over an English product**. Dialect behaviour,
  retrieval and evaluation were built for Arabic first.
- It is **not independently audited**. Treat the security evidence as
  engineering work in progress toward that bar.

## Author

Built by **Hatem Shalaby** — Contact Centre Operations & AI Implementation Lead,
WFM & CX Transformation.

- **GitHub:** [github.com/Hatemshalaby15071979](https://github.com/Hatemshalaby15071979)
- **LinkedIn:** [linkedin.com/in/hatem-shalaby-202902127](https://www.linkedin.com/in/hatem-shalaby-202902127/)

## Licence

MIT. See [`LICENSE`](LICENSE).

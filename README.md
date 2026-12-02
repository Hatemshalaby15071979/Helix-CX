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

<!-- No frozen test count is printed here: it decays silently. The dated,
     reproducible record is docs/closure/evidence.md; CI is the live status. -->

<!-- badges:end -->

</div>

## What it is

Helix-CX is a bilingual Arabic/English assistant for contact-centre agents. It
searches the company's own procedures, answers with citations, asks a named
person to approve anything consequential, and keeps an audit record of what
happened. It is multi-tenant by construction and built to run on infrastructure
you own.

It is written for the Arabic that customers actually speak — Egyptian and Gulf
dialects included — not an English product with an Arabic translation layer
bolted on.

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
  are **disabled by default**.  The OpenAI-compatible adapters
  (`VOICE_STT_PROVIDER=openai` / `VOICE_TTS_PROVIDER=openai`) support any
  endpoint that speaks `/audio/speech` and `/audio/transcriptions` —
  including a locally running VoiceStudio.  E1: technical evidence collected
  against VoiceStudio (local); owner sign-off PENDING; not valid for any other
  provider.  See
  [`ops/voice-evidence/live_acceptance.py`](ops/voice-evidence/live_acceptance.py)
  and the S1 entry in
  [`docs/closure/evidence.md`](docs/closure/evidence.md).
- **Isolates tenants in the database.** PostgreSQL row-level security plus an
  HMAC-signed tenant context, enforced by a runtime role that is
  `NOSUPERUSER` / `NOBYPASSRLS` — not only application-side filters.
- **Shows supervisors what happened.** Conversation, approval and operational
  views, Prometheus metrics and OpenTelemetry traces.

## Where it stands

Status first, because it matters more than the feature list.

- **Engineering acceptance is green** for everything that can legitimately run
  in this environment: the full PostgreSQL suite, migrations, lint, secret
  scanning, browser and accessibility automation, and real-PostgreSQL RLS
  attack tests. The dated, reproducible record is
  [`docs/closure/evidence.md`](docs/closure/evidence.md); CI is the live status.
- **Production deployment is NO-GO.** The mandatory external gates remain open:
  live STT/TTS execution against the operator-chosen production provider
  (E1: technical evidence collected against VoiceStudio, local; owner
  sign-off PENDING; not valid for any other provider — see the S1 entry in
  [`docs/closure/evidence.md`](docs/closure/evidence.md)), a human
  screen-reader sign-off, provisioned production
  infrastructure (TLS, proxy, secrets, monitoring), production-equivalent
  backup/restore, and explicit owner authorization. The approval register is
  intentionally empty — no name, signature or date has been invented. See
  [`docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md).
- **No independent external security audit** has been performed. The security
  work here is engineering evidence, not an assurance certificate.
- **A green suite is not a deployment authorisation.** The code is honest about
  the difference; this README is too.

## Quick start (development)

You need Python 3.11+, PostgreSQL with `pgvector`, Redis, and an
Ollama-compatible endpoint for chat and embeddings (the default models are named
in `backend/.env.example`). Voice is optional and off by default.

```bash
cd backend

python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# Fill DATABASE_URL and REDIS_URL, then generate the secrets:
#   SECRET_KEY            python3 -c "import secrets; print(secrets.token_urlsafe(48))"
#   TENANT_CONTEXT_HMAC_SECRET   openssl rand -hex 32
#   THROTTLE_ACCOUNT_KEY_SECRET  python3 -c "import secrets; print(secrets.token_urlsafe(48))"

docker compose up -d db redis      # or point DATABASE_URL/REDIS_URL at your own services
alembic upgrade head
uvicorn app.main:app --reload
```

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
- **Secrets stay out of the repository.** Gitleaks runs over history and the
  working tree; its allowlist names exact synthetic values and paths, never a
  blanket ignore.

The governing rules are in [`00_CONSTITUTION.md`](00_CONSTITUTION.md) and
[`governance.md`](governance.md). Operational detail is in
[`docs/SECURITY_HARDENING.md`](docs/SECURITY_HARDENING.md).

## Repository map

```
backend/            FastAPI application, agents, migrations, tests
  app/              API, agents, services, models, voice, web surface
  alembic/          Migration chain
  tests/            PostgreSQL, Redis, browser and security suites
docs/               Architecture, acceptance, operations and closure records
ops/                Reverse-proxy examples and voice evidence fixtures
scripts/            Preflight and tenant-secret rotation
00_CONSTITUTION.md  The rules this repository is held to
agents.md           Build ledger and activity log
```

[`backend/REPO_STRUCTURE.md`](backend/REPO_STRUCTURE.md) is the detailed file
and data-model reference.

## Documentation

| Document | What it answers |
|---|---|
| [`docs/README.md`](docs/README.md) | Index of every document in `docs/` |
| [`docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md) | Current release status, external gates and the empty approval register |
| [`docs/PHASE_8_OPERATIONS_RUNBOOK.md`](docs/PHASE_8_OPERATIONS_RUNBOOK.md) | Configuration, migrations, retention, rotation and rollback |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Deployment architecture and preflight |
| [`docs/SECURITY_HARDENING.md`](docs/SECURITY_HARDENING.md) | Security controls and their evidence |
| [`docs/PHASE_9_SCREEN_READER_CHECKLIST.md`](docs/PHASE_9_SCREEN_READER_CHECKLIST.md) | The 18-workflow human accessibility gate |
| [`docs/closure/evidence.md`](docs/closure/evidence.md) | Dated closure evidence, commands and results |
| [`agents.md`](agents.md) | Build ledger: what changed, when, and why |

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

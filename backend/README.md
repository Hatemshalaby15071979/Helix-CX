# Helix-CX backend

The FastAPI application behind **Helix-CX**, the Arabic Enterprise Contact
Centre AI Platform. Start with the root [`README.md`](../README.md) for the
product overview, status and security model.

**Status:** engineering acceptance is green for everything runnable in this
environment; **production deployment is NO-GO** pending the external gates in
[`../docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](../docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md).
Voice is disabled by default.  The OpenAI-compatible adapters
(`VOICE_STT_PROVIDER=openai` / `VOICE_TTS_PROVIDER=openai`) are available for
any `/audio/speech` + `/audio/transcriptions` endpoint, including a locally
running VoiceStudio.  E1: technical evidence collected against VoiceStudio
(local); owner sign-off PENDING; not valid for any other provider.  See
[`../ops/voice-evidence/live_acceptance.py`](../ops/voice-evidence/live_acceptance.py)
for the acceptance script and the S1 entry in
[`../docs/closure/evidence.md`](../docs/closure/evidence.md).

## Stack

| Layer | Technology |
|---|---|
| API | FastAPI (async), Pydantic v2 |
| Data | SQLAlchemy 2.0, Alembic, PostgreSQL 16 + `pgvector`, Redis |
| AI | LangGraph supervisor and specialists, Ollama-compatible chat/embedding endpoint |
| Web | Jinja2 templates and HTMX, bilingual RTL/LTR |
| Operations | Prometheus metrics, OpenTelemetry traces, structured redacted logs |

## Quick start

### Prerequisites

- Python 3.11+
- PostgreSQL with the `pgvector` extension
- Redis
- An Ollama-compatible endpoint for chat and embeddings (models are named in
  `.env.example`)

### Install and run

```bash
git clone https://github.com/Hatemshalaby15071979/Helix-CX.git
cd Helix-CX/backend

python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# Fill DATABASE_URL and REDIS_URL, then generate:
#   SECRET_KEY                    python3 -c "import secrets; print(secrets.token_urlsafe(48))"
#   TENANT_CONTEXT_HMAC_SECRET    openssl rand -hex 32
#   THROTTLE_ACCOUNT_KEY_SECRET   python3 -c "import secrets; print(secrets.token_urlsafe(48))"

alembic upgrade head
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`; API docs are at `/docs` outside production.

### Docker (development)

```bash
docker compose up -d
```

`docker-compose.yml` is a development composition and its defaults are
placeholders. Do not treat it as a production deployment.
`docker-compose.prod.yml` is a validated template with required secrets and has
not been deployed.

## API surfaces

All routes below are under `/api/v1`.

| Area | Routes |
|---|---|
| Health | `GET /health`, `/health/live`, `/health/ready`, `/health/database`, `/health/redis` |
| Authentication | `POST /auth/token`, `POST /auth/token/refresh`, `POST /auth/logout`, `GET /auth/me` |
| Customers | `GET/POST /customers` |
| Knowledge | `GET/POST /knowledge` |
| Conversations | `/conversations` and message routes |
| Tools | `GET /tools`, `POST /tools/{tool_name}/execute` |
| Approvals | `GET/POST /approvals` |
| Agents | `/agents` planning and execution routes |
| Voice | `/voice` session and ticket routes, disabled by default |

## Tests

```bash
pytest -q
```

The full suite needs its own migrated PostgreSQL database and a real Redis. It
must start from a fresh database: `tests/test_api.py` and
`tests/test_token_lifecycle.py` drop and recreate tables on the shared test URL,
so the PG-schema tests run first. The CI-equivalent environment and commands are
recorded in [`../docs/closure/evidence.md`](../docs/closure/evidence.md).

Skipped tests are the real-provider/Ollama cases; they are not silently passed.

The session fixture drops every table on exit, so it refuses to run unless the
test database name ends in `_test` (or `HELIX_ALLOW_DESTRUCTIVE_TEST_DB=1` is
set and the name still contains `test`). Never point `TEST_DATABASE_URL` at a
pilot or production database.

## RBAC roles

| Role | Description | Hierarchy |
|---|---|---|
| `superadmin` | System-wide administration | 100 |
| `admin` | Tenant administration | 90 |
| `manager` | Department management | 80 |
| `supervisor` | Team supervision | 70 |
| `kbase` | Knowledge base management | 60 |
| `agent` | Customer interaction | 50 |
| `auditor` | Compliance and auditing | 40 |
| `viewer` | Read-only access | 10 |

## Current state

Phases 0–13 are recorded in [`../AGENTS.md`](../AGENTS.md) and
[`../docs/archive/BUILD_LEDGER.md`](../docs/archive/BUILD_LEDGER.md); the dated gate results are in
[`../docs/closure/evidence.md`](../docs/closure/evidence.md). A green suite is
not a deployment authorisation: live speech providers, human screen-reader
sign-off, production infrastructure and owner authorization are still open.

## Where to look next

- [`../README.md`](../README.md) — product overview and honest status
- [`../docs/README.md`](../docs/README.md) — index of every document
- [`REPO_STRUCTURE.md`](REPO_STRUCTURE.md) — file and data-model reference
- [`../docs/PHASE_8_OPERATIONS_RUNBOOK.md`](../docs/PHASE_8_OPERATIONS_RUNBOOK.md) — operator procedures
- [`../docs/PHASE_4_AGENT_ARCHITECTURE.md`](../docs/PHASE_4_AGENT_ARCHITECTURE.md) — agent design

## Licence

MIT. See [`../LICENSE`](../LICENSE).

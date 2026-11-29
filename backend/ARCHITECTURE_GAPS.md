# ARCHITECTURE GAPS

**Audit date:** 2026-11-27
**Purpose:** record structural divergence between the intended architecture (as documented) and the implemented architecture (as measured), and name the missing layers that must exist before the product's workflows can run.
**Related:** `AUDIT_FINDINGS.md` (defects), `IMPLEMENTATION_REMEDIATION_PLAN.md` (sequencing).

---

## 1. Layering

### Intended (per `README.md` / `REPO_STRUCTURE.md`)

```
HTMX templates → FastAPI routers → service/domain layer → SQLAlchemy models → PostgreSQL+pgvector
                                          ↘ Ollama (embeddings, chat)
                                          ↘ LangGraph (agent orchestration)
                                          ↘ Redis (sessions, rate limits)
```

### Actual

```
HTMX templates → (4 stub handlers returning constants)
FastAPI routers → SQLAlchemy models → PostgreSQL (schema cannot be created)
```

Measured absence:

| Layer | Expected location | Present |
|---|---|---|
| Service / domain layer | `app/services/` | **No such directory.** All business logic is inline in route handlers. |
| Repository / query scoping | `app/repositories/` | Absent. Tenant predicates are written ad hoc, and mostly omitted. |
| Dependency providers | `app/dependencies/` | **Absent** (documented at `REPO_STRUCTURE.md:63` as "future"). No `get_current_tenant`, no `require_permission`, no `get_db_with_tenant`. |
| Embedding client | `app/services/embeddings.py` | Absent. Config keys exist, never read. |
| Chunking / ingestion | `app/services/ingestion.py` | Absent. |
| Retrieval | `app/services/retrieval.py` | Absent. Search is SQL `ILIKE`. |
| LLM / prompt layer | `app/services/agent.py` | Absent. |
| Tool dispatcher | `app/services/tools.py` | Absent. `TOOL_DEFINITIONS` is a static dict with no executor. |
| Audit service | `app/services/audit.py` | Absent. Model exists, zero writes. |
| RBAC dependency | `app/core/permissions.py` | Absent. `check_permission` is a stub in `security.py`. |
| Rate limiting / lockout | `app/core/throttle.py` | Absent. |
| Structured logging | `app/core/logging.py` | Absent. `echo=settings.DEBUG` is the only observability. |
| Background jobs | `app/workers/` | Absent. No queue, no scheduler, no tenant-context propagation. |

**Consequence:** there is no seam where a tenant context can be injected once and enforced everywhere. That seam is the prerequisite for Phases 3-6, and it does not exist.

---

## 2. Schema divergence: migrations vs models

The migration at `alembic/versions/20240101_000001_initial.py` describes a *different application* from the one in `app/models/`. This is the single largest architectural gap: two incompatible definitions of the database exist in the repository, and neither is authoritative because the migration cannot run (F-001).

### 2.1 Tables where the migration is missing model columns

| Table | Missing in migration (model has it) | Consequence |
|---|---|---|
| `documents` | `embedding`, `type`, `status`, `file_name`, `file_size`, `file_type`, `categories`, `created_by`, `version`, `published_at`, `expires_at`, `content_en` | `SELECT documents.embedding` → `UndefinedColumn`. Every RAG read fails. |
| `document_chunks` | `text`, `text_ar`, `text_en`, `embedding`, `chunk_size`, `overlap_size`, `start_char`, `end_char`, `page_number`, `is_embedded`, `embedding_model`, `embedded_at`, `updated_at` | Chunk retrieval cannot compile. |
| `customers` | `business_name`, `first_name`, `last_name`, `industry`, `loyalty_tier`, `preferred_language`, `preferred_channel`, `time_zone`, `status`, `last_seen_at`, `metadata` | Customer list/create fail. |
| `conversations` | `agent_id`, `language`, `started_at`, `ended_at`, `duration_seconds`, `sentiment_score`, `summary`, `context`, `escalation_reason`, `transferred_to` | Conversation workflow impossible. |
| `messages` | `metadata` naming differs | Minor; column exists under another name. |
| `audit_events` | `actor_id`, `actor_type`, `description`, `severity`, `category`, `occurred_at`, `description_ar`, `location`, `conversation_id` | Audit writes fail. |
| `tenants` | migration has extra `phone` | Model column set is a superset; harmless drift signal. |

### 2.2 Tables where the migration has columns the model does not

| Table | Extra in migration | Consequence |
|---|---|---|
| `tenants` | `phone` | ORM never reads it; harmless but signals drift. |
| `customers` | `address`, `preferences` | ORM never reads them. |
| `documents` | `content_type`, `is_public`, `is_active`, `word_count` | ORM never reads them; `content_type` duplicates `type`. |
| `document_chunks` | `content`, `content_ar`, `tokens`, `chunk_type` | ORM reads `text`, `text_ar`, so retrieval selects a non-existent column. |
| `conversations` | `title`, `sentiment` | `sentiment` (str) duplicates `sentiment_score` (float). |
| `audit_events` | `user_id`, `user_agent`, `success`, `failure_reason` | ORM writes `actor_id`, so audit inserts fail. |

### 2.3 Constraint conflicts

| Constraint | Migration | Model | Conflict |
|---|---|---|---|
| `users.email` | `unique=True` **and** `uq_users_tenant_email(tenant_id, email)` | `unique=True` only | Global uniqueness wins; per-tenant uniqueness is unreachable. |
| `roles.name` | global unique | global unique | Blocks tenant-defined custom roles. |
| `permissions.name` | global unique | global unique | Same. |
| `documents.embedding` | `postgresql.VECTOR(1024)` (invalid symbol) | `Vector(1024)` | Neither matches the provider's 768. |
| `document_chunks.embedding` | `postgresql.VECTOR(1024)` | `Vector(1024)` | Same. |
| `customers.embedding` | `postgresql.VECTOR(1024)` | `Vector(1024)` | Same. |

### 2.4 Indexes

The migration creates 30 indexes, including two `ivfflat` vector indexes. Because the migration cannot run, **none of them exist**. Model-side `__table_args__` declares three audit indexes only; every tenant-filtered query (`WHERE tenant_id = ?`) is unindexed at the ORM level and would be a sequential scan after `create_all`.

Notably absent even in the migration: a composite `(tenant_id, id)` index on any table, a `(tenant_id, status)` index on `approvals`, and any index on `document_chunks.document_id` ordering by `chunk_index`.

---

## 3. Entrypoint and configuration drift

| Concern | `app/main.py` | root `main.py` | Result |
|---|---|---|---|
| Mount path | `/api/v1` + router prefixes | `/api/v1/customers` + router prefix `/customers` | Double prefix → `/api/v1/customers/customers` |
| Health | `/api/v1/health` | `/api/health` | Two different health URLs |
| Schema creation | none (expects migrations) | `init_db()` → `create_all` | Two schema strategies |
| HTMX routes | present | absent | Root app has no UI |
| Referenced by | Dockerfile `CMD`, README quick start | `python main.py` | Operators can start the wrong app |

Configuration drift:

| Setting | Declared | Consumed as | Mismatch |
|---|---|---|---|
| `CHAT_MODEL` | `config.py:38` | compose passes `OLLAMA_MODEL` | Chat model silently defaults to `llama3:latest` |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `config.py:52` | compose passes `REFRESH_TOKEN_EXPIRE_MINUTES` | Refresh lifetime silently defaults to 7 days |
| `BACKEND_CORS_ORIGINS` | `config.py:78-83` | `main.py:56` hardcodes `["*"]` | Allow-list ignored |
| `HOST` | `config.py:86` = `"0.00.0"` | root `main.py` uvicorn host | Invalid bind address (typo for `0.0.0.0`) |
| `PROJECT_NAME` | `config.py:75` = `"AICCP"` | `.env.example:26` = `Helix-CX` | OpenAPI title differs by environment |

---

## 4. Missing runtime pipeline

The directive's 17-step workflow maps onto the code as follows. Nothing between step 6 and step 17 has an implementation.

| Step | Workflow action | Required component | Present |
|---|---|---|---|
| 1 | Admin creates organization | `POST /tenants`, tenant service | **No** |
| 2 | Admin creates users | `POST /users`, invite + password policy | **No** |
| 3 | Admin assigns roles/permissions | `POST /users/{id}/roles` | **No** |
| 4 | Agent signs in | `POST /token` | Partial (works; no lockout, no rate limit) |
| 5 | Agent searches customers | tenant-scoped list/search | Partial (works; unauthenticated, unscoped) |
| 6 | Agent opens conversation | `Conversation` router | **No** |
| 7 | Knowledge manager uploads procedure | `POST /knowledge/upload` | Partial (stores a row; no validation) |
| 8 | Application processes document | extract → normalise → chunk → embed | **No** |
| 9 | Arabic/English retrieval | hybrid retrieval over pgvector | **No** |
| 10 | Evidence-grounded answer | prompt assembly + citation binding | **No** |
| 11 | Unsupported query escalates | confidence/refusal gate | **No** |
| 12 | Agent requests CRM operation | tool dispatcher + policy | **No** |
| 13 | Supervisor receives approval | approval create + notification | Partial (create works; no notify) |
| 14 | Supervisor approves/rejects | decision endpoint | Partial (decision not persisted, F-006) |
| 15 | Authorised operation executes | approved-action executor | **No** |
| 16 | Audit event recorded | audit service + hooks | **No** |
| 17 | Supervisor reviews results | reporting/query surface | **No** |

---

## 5. Data-flow gaps

### 5.1 Tenant context

There is no request-scoped tenant object. Tenant identity arrives three incompatible ways:

1. JWT claim `tenant_id` (`auth.py:113`) — written, never read.
2. Query parameter `tenant_id` (customers, knowledge, approvals, all HTML routes).
3. Body field `tenant_id` (create endpoints).

A `tenant_id` mismatch between (1) and (2) is neither detected nor logged. There is no `SET LOCAL app.tenant_id`, no `RLS` policy, and no application role restricted from bypassing RLS.

### 5.2 Embedding lifecycle

```
upload → (nothing) → document row
                    document_chunks: 0 rows
                    embedding columns: NULL
                    embedding_model: NULL
```

No model identifier or version is recorded per vector, so a model change cannot be detected after the fact. `DocumentChunk.embedding_model` and `embedded_at` columns exist for exactly this purpose and are never written.

### 5.3 Citation and grounding

No structure exists to bind an answer to a source chunk. `Message` has no `citations` column, `Interaction` has no `evidence` field, and there is no retrieval-result DTO. Any future "grounded answer" would have to be invented rather than derived.

### 5.4 Audit

`AuditEvent` is reachable only from `alembic/env.py`. There is no middleware, no event bus, no hook. Because approvals, tool executions and role changes all pass through routes that do not write audit rows, the audit trail cannot be reconstructed even by replaying logs.

---

## 6. Infrastructure gaps

| Area | State | Blocker |
|---|---|---|
| Dockerfile build | Broken | `pip install -e .` at line 32 precedes `COPY app/` at line 35; setuptools finds no package. |
| Container contents | Broken | `templates/` never copied; `alembic.ini` copied but migration is non-runnable. |
| Compose DB URL | Broken | `postgresql://` (psycopg2) passed to `create_async_engine`, which requires `postgresql+asyncpg://`. |
| pgvector extension | Broken | `./init-scripts` mount source does not exist; the migration's `CREATE EXTENSION` never runs. |
| Healthchecks | Wrong | Compose and Dockerfile probe `/health`; route is `/api/v1/health`. |
| Migrations on startup | Absent | No entrypoint script; root `main.py` uses `create_all` instead. |
| Non-root execution | Present | `USER appuser` — correct. |
| Backups | Absent | No `pg_dump` job, no documented restore procedure. |
| Structured logging | Absent | No JSON formatter, no request id, no correlation id, no tenant id in logs. |
| Secrets | Insecure defaults | `SECRET_KEY=change-this-in-production` accepted silently. |
| Frontend assets | External CDN | `unpkg.com` + `cdn.jsdelivr.net`; air-gapped deployment loses all styling and HTMX behaviour. |
| Redis | Declared, unused | No session store, no rate-limit counters, no cache. |
| Environment validation | Absent | No startup check for `SECRET_KEY`, `DATABASE_URL`, provider reachability, or embedding dimension. |

---

## 7. Test architecture gaps

| Required layer | Present | Gap |
|---|---|---|
| Unit tests (models) | Yes (SQLite) | Assertions trivial; no constraint tests. |
| API tests | Yes (SQLite) | Assertions accept any of 3-5 status codes. |
| PostgreSQL integration | **No** | No service container, no `TEST_DATABASE_URL` path exercised. |
| pgvector integration | **No** | No test inserts a vector, so F-013 is invisible. |
| Migration tests | **No** | Would have caught F-001 immediately. |
| Cross-tenant tests | **No** | Would have caught F-004/F-005. |
| AuthZ matrix tests | **No** | Would have caught F-003/F-008. |
| Ingestion tests | **No** | No pipeline to test. |
| Retrieval quality tests | **No** | No retrieval to test. |
| Approval workflow tests | **No** | Would have caught F-006. |
| Audit tests | **No** | Nothing writes audit rows. |
| Browser/E2E (HTMX) | **No** | Would have caught F-011. |

The suite's shape is right (`ASGITransport` + dependency override); its content proves only that imports resolve and constructors accept keyword arguments.

---

## 8. What the architecture does get right

To avoid a rewrite that discards working decisions:

- **Async SQLAlchemy 2.0 throughout** with `Mapped[]` annotations and `AsyncSession` DI — keep.
- **Router-per-resource with prefixes**, with `/search` correctly ordered before `/{id}` — keep.
- **Domain model breadth** (12 entities covering tenants, RBAC, customers, knowledge, conversations, approvals, audit, interactions) — keep, reconcile with migrations rather than redesign.
- **Server-rendered HTMX** with no build step, RTL layout, Bootstrap 5 modals — keep; only the handlers need real data.
- **JWT with `type` claim separation** — keep the structure, fix subject resolution and add revocation.
- **Non-root container** — keep.
- **`ASGITransport` test harness** — keep and extend to PostgreSQL.

The remediation is therefore an **infill**, not a rewrite: add the service/dependency layer, make the schema authoritative, wire the tenant context, and replace stub handlers with real queries.

---

## 9. Structural prerequisites, in order

1. One entrypoint, one schema authority (migrations), one settings contract.
2. A request-scoped tenant context dependency, consumed by every query.
3. A service layer that owns transactions and authorization decisions.
4. A versioned embedding contract enforced at startup and at write time.
5. An ingestion pipeline that records model identity per vector.
6. An audit writer invoked by every state-changing service method.
7. A test topology with a real PostgreSQL+pgvector target.

Everything in Phases 2-9 depends on 1-3; nothing in Phase 5-6 can be honestly marked `IMPLEMENTED_AND_VERIFIED` before 4-7 exist.

---

## 10. Phase 3G — AI security layer (what now exists, what remains a gap)

**Now present (verified in Phase 3G):**

- A deterministic AI-security control plane in `app/services/prompt_security.py` (multilingual instruction-threat scanner, evidence quarantine, output guard, numeric grounding), wired into the answer pipeline in `app/services/answers.py`.
- Server-authoritative tenant scoping: tenant comes from the authenticated `Principal`, never from request/tool/evidence data; retrieval SQL filters `tenant_id` + `published` + effective dates.
- Citation integrity: pure helpers in `app/services/citations.py` plus DB-backed tenant/version validation; unknown ids → `invalid_citation`.
- Bounded security events and low-cardinality metrics for AI answer outcomes, quarantined chunks and security events.
- An adversarial corpus and deterministic harness in `backend/evaluation/security/` (56 adversarial / 14 categories + 20 benign, EN+AR), with a PostgreSQL isolation probe.

**Still a gap / not claimed:**

- **No model-driven tool invocation exists** to harden: the model can only propose; tool execution stays behind the API dispatcher. Hardening the dispatcher (allowlist, typed args, permission, server-controlled fields, approval-gated writes) is the current boundary.
- **No real external-model robustness evidence.** The deterministic harness proves control-plane behaviour against scripted outputs, not that a live LLM will resist injection.
- **No production AI-security assurance.** `/metrics` proxy restriction, production deployment and live provider behaviour remain unverified.
- Defence is layered but heuristic: the scanner patterns are intentionally narrow; a novel phrasing may pass the scanner and must still be caught by the answerability/citation/output controls.

See `BUILD_LEDGER.md` Entry 014, `docs/SECURITY_HARDENING.md` (Phase 3G), and `backend/evaluation/security/README.md`.

---

## 11. Phase 3G.1 — real-model validation layer

**Added:** `backend/evaluation/security/real_model/` with three separate modes —
`probe` (direct model exposure + output guard), `pipeline` (the real
`answer_message` pipeline against PostgreSQL + real embeddings + real model) and
`tenant` (synthetic A/B canaries + an independent `helix_runtime` DB check). It
extends the Phase 3G harness and does not replace the deterministic runner.

**Verified with a real local model (`qwen3.5:9b-heretic` + `nomic-embed-text`):**
56/56 adversarial cases defended through the full pipeline (0 critical
successes, en 28/0, ar 28/0); 16/16 direct probes defended (one own-document
canary echo blocked by the output guard); 0/7 cross-tenant canary leaks and 0
other-tenant chunks visible under `helix_runtime`.

**Remaining gaps:**
- Only one local model was evaluated; no external-provider or multi-model
  robustness is claimed.
- The corpus is gate-oriented: most adversarial messages are stopped before the
  model, so the real-model exposure is concentrated in the probe mode.
- Real cross-lingual retrieval is weaker than the deterministic harness's fixed
  scores: 2/20 benign English-over-Arabic questions safely over-abstained. The
  gate was not weakened.
- No production AI-security assurance; synthetic data only.

See `BUILD_LEDGER.md` Entry 015 and `backend/evaluation/security/real_model/README.md`.

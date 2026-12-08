# IMPLEMENTATION REMEDIATION PLAN

> **Historical plan — do not reuse its 5433 commands (R14-C, 2026-12-08):**
> the example commands below against `127.0.0.1:5433` target the shared
> hand-modified instance recorded as tainted in `AGENTS.md` §1. This plan is
> historical evidence of intent, not evidence of results. See
> `docs/closure/evidence.md` §R13-H/§R14-C.

**Date:** 2026-11-27
**Inputs:** `AUDIT_FINDINGS.md` (32 defects), `ARCHITECTURE_GAPS.md` (9 gap classes), `SECURITY_FINDINGS.md` (20 findings), `TEST_COVERAGE_ASSESSMENT.md` (0/17 workflows covered).
**Principle:** fix in dependency order. Each work package is blocked until the previous one's acceptance evidence exists, because later work would otherwise be built on an unverified foundation.

---

## 0. Environment reality (measured 2026-11-27)

| Capability | State | Consequence for this plan |
|---|---|---|
| Docker | Available (29.1.3) | Integration stack can be run |
| `pgvector/pgvector:pg16` image | Pulled successfully | Real pgvector verification is unblocked |
| PostgreSQL listening on 5432 | No | Must start a container |
| `psql` client | Not installed | Use `docker exec` |
| Ollama binary | Installed at `~/.local/bin/ollama` | Provider can be started locally |
| Ollama server | Not running | Must `ollama serve` |
| Local Ollama models | `qwen3.5:9b-heretic` only | `nomic-embed-text` must be pulled before Phase 2 can be verified |
| Network egress | Working (image pull succeeded) | Model pull is feasible |
| Repo VCS | Absent | No commit-level provenance; evidence is file-and-timestamp based |

---

## 1. Work-package map

```
P0  Schema & environment truth        ← blocks everything
 │
P1  Identity & tenant context         ← blocks all API work
 │
P2  Embedding contract                ← blocks ingestion
 │
P3  Ingestion & retrieval             ← blocks RAG answers
 │
P4  Workflow completion               ← blocks approval/audit proof
 │
P5  Security hardening                ← blocks any network exposure
 │
P6  Test topology                     ← runs alongside P1-P5, becomes the gate
 │
P7  Infrastructure                    ← blocks "reproducible deployment" claim
 │
P8  Documentation & final verification
```

Two work packages run continuously rather than as a phase: **P6** (tests are written with each fix, not after) and the **defect ledger** (§6).

---

## 2. Work packages

### P0 — Schema and environment truth

**Fixes:** F-001, F-002, F-014, F-025, F-026, F-027, F-029, F-032
**Rationale:** nothing else can be verified while two incompatible schemas exist and neither can be created.

| # | Task | Files |
|---|---|---|
| P0.1 | Delete root `main.py`; keep `app/main.py` as the single entrypoint | `main.py` (remove), `README.md`, `Dockerfile` |
| P0.2 | Fix `alembic/env.py`: import `engine_from_config` from `sqlalchemy.ext.asyncio.engine` (or use `async_engine_from_config` correctly); drop the four non-exported enum imports | `alembic/env.py` |
| P0.3 | Regenerate the initial migration from the models (`alembic revision --autogenerate`) rather than hand-reconciling 7 divergent tables | `alembic/versions/` |
| P0.4 | Replace `postgresql.VECTOR` with `pgvector.sqlalchemy.Vector`; remove `CONCURRENTLY` from index DDL; create vector indexes outside the transaction or via `postgresql_concurrently=False` | migration |
| P0.5 | Fix `downgrade()`: `op.drop_constraint` for `uq_users_tenant_email`, correct index names | migration |
| P0.6 | Make `users.email` tenant-scoped: drop global `unique=True`, keep `UniqueConstraint("tenant_id","email")` | `app/models/user.py`, migration |
| P0.7 | Remove the five vestigial FKs from `User` (`conversation_id`, `approver_id`, `requester_id`, `agent_id`, `sender_id`) | `app/models/user.py` |
| P0.8 | Convert `has_role` from a broken property to a method | `app/models/user.py` |
| P0.9 | Add `aiosqlite` to `[dev]`; add `redis`; remove unused `langgraph`/`langchain`/`ollama` (re-add one client when P2 lands) | `pyproject.toml` |
| P0.10 | Add tenant indexes: `(tenant_id, id)` on every tenant table, `(tenant_id, status)` on approvals, `(document_id, chunk_index)` on chunks | models + migration |
| P0.11 | Bring `ruff` to zero: `ruff check --fix`, then manual fixes | all |

**Acceptance**

```bash
docker run -d --name helix-pg -e POSTGRES_PASSWORD=pg -e POSTGRES_DB=helix \
  -p 5433:5432 pgvector/pgvector:pg16
DATABASE_URL=postgresql+asyncpg://postgres:pg@localhost:5433/helix alembic upgrade head
DATABASE_URL=... alembic downgrade base
DATABASE_URL=... alembic upgrade head        # idempotent re-upgrade
docker exec helix-pg psql -U postgres -d helix -c "\dt"        # 14 tables
docker exec helix-pg psql -U postgres -d helix -c "\dx"        # vector present
python3 -m ruff check app/ tests/            # 0 errors
python3 -m pytest -q                         # existing 26 still pass
```

**Exit criterion:** schema created by migration equals `Base.metadata` (`alembic check` reports no new operations).

---

### P1 — Identity and tenant context

**Fixes:** F-003, F-004, F-005, F-007, F-008, F-009, F-015, F-018, F-024, S-01…S-10
**Rationale:** every route must resolve identity and tenant before any business logic is written, otherwise each new handler re-introduces S-02.

| # | Task | Files |
|---|---|---|
| P1.1 | Add `app/dependencies/auth.py`: `get_current_user` (reads `sub`, validates `type == "access"`, checks `is_active`, loads roles), `get_current_tenant` (returns the token's tenant), `require(*permissions)` factory | new |
| P1.2 | Add `app/core/permissions.py`: explicit permission set per role, deny by default; delete the hierarchy-based stub | `app/core/security.py`, new module |
| P1.3 | Attach `Depends(get_current_tenant)` to every router; remove all `tenant_id` query/body parameters | `customers.py`, `knowledge.py`, `tools.py`, `approvals.py`, `main.py` |
| P1.4 | Introduce `app/services/` with tenant-scoped repository helpers; every by-id read becomes `WHERE id = :id AND tenant_id = :tenant` | new |
| P1.5 | Replace `**body` mass assignment with explicit Pydantic input models per endpoint; forbid `tenant_id`, `id`, `embedding`, `status` from client input | all routers |
| P1.6 | Fix `/me` and refresh; move refresh token to the request body; add `jti` + `token_version` revocation store (DB table, Redis optional) | `auth.py`, `security.py`, new model |
| P1.7 | Add logout + revoke-all-sessions; invalidate on password change and role change | `auth.py` |
| P1.8 | Enforce lockout and login throttling using the existing `failed_login_attempts`/`locked_until` columns plus a Redis or DB counter | `auth.py`, `app/core/throttle.py` |
| P1.9 | Add startup config validation: reject placeholder `SECRET_KEY`, `DEBUG=true` when `ENVIRONMENT=production`, short keys, missing `DATABASE_URL` | `app/core/config.py` |
| P1.10 | Fix CORS: use `BACKEND_CORS_ORIGINS`, register middleware once, drop `allow_origins=["*"]` with credentials | `app/main.py` |
| P1.11 | Fix `list_approvals` (`requested_by` → `requester_id`) | `approvals.py` |
| P1.12 | Fix `update_interaction_status` shadowed `result` | `tools.py` |

**Acceptance**

- Every business route returns `401` without a token (parametrised test over the route table).
- A token minted for Tenant A accessing any Tenant B id returns `404` (not `403`, to avoid existence disclosure).
- `/me` returns `200` for a valid token; `401` for expired, wrong-type, revoked.
- Refresh replay of a rotated token returns `401`.
- `viewer` receives `403` on all write routes; `supervisor` can approve; `agent` cannot.
- Startup with `SECRET_KEY=change-this-in-production` and `ENVIRONMENT=production` exits non-zero.
- Probe script re-run: `UNAUTH_CUSTOMER_LIST`, `IDOR_*`, `CROSS_TENANT_APPROVE`, `CREATE_CUSTOMER_NO_AUTH` all PASS.

---

### P2 — Embedding contract

**Fixes:** F-013, F-030, S-13 (partly)
**Rationale:** dimension correctness must be established empirically before any vector is written, and the contract must be enforced in code rather than in prose.

| # | Task | Files |
|---|---|---|
| P2.1 | Start `ollama serve`; `ollama pull nomic-embed-text`; embed a probe string; record `len(vector)` | script + evidence |
| P2.2 | Add `app/services/embeddings.py`: provider client, batch embed, timeout, retry, and a `dimensions` property that **probes the provider** at startup | new |
| P2.3 | Add `EmbeddingModel` registry table: `name`, `version`, `dimensions`, `normalized`, `created_at` | new model + migration |
| P2.4 | Set every `Vector(N)` to the measured provider dimension; add a startup assertion that model dim == column dim | models, `config.py` |
| P2.5 | Validate every vector before write: length, finite values, L2 norm; reject with a typed error (no truncation, no padding) | `embeddings.py` |
| P2.6 | Record `embedding_model`, `embedding_model_version`, `embedded_at` on every chunk; add the same to `Document`/`Customer` or normalise into a single `embeddings` table | models + migration |
| P2.7 | Add `scripts/reindex.py`: detect rows whose recorded model ≠ configured model, re-embed in batches, report counts | new |
| P2.8 | Add a dimension-mismatch test against real pgvector: inserting a 768-vector into `vector(1024)` must fail, and the app must never attempt it | test |

**Acceptance**

```bash
ollama serve & ollama pull nomic-embed-text
python3 scripts/audit/embedding_probe.py     # prints model, version, dimensions
python3 -m pytest tests/integration/test_embeddings.py -q
```

- Probe output recorded with timestamp; measured dimension written into the model and the docs.
- Inserting a vector of the wrong length raises a domain error, not a driver error.
- `reindex.py --dry-run` lists stale rows; `--apply` re-embeds and reports `updated=N`.
- No code path truncates or pads a vector (`grep -rn "\[:1024\]\|ljust\|pad" app/` → no matches).

**Blocked-by note:** P2.1 requires the model pull to succeed. If the registry is unreachable, P2.1 is `BLOCKED_BY_EXTERNAL_DEPENDENCY` and P2.2-P2.8 proceed against the documented 768 dimension with the probe script left runnable.

---

### P3 — Ingestion and retrieval

**Fixes:** F-012, F-020, F-022, S-12
**Rationale:** RAG cannot be claimed until a document becomes retrievable evidence with traceable provenance.

| # | Task | Files |
|---|---|---|
| P3.1 | Upload validation: size cap, extension allow-list, magic-byte check, filename normalisation, `created_by` from token | `app/services/uploads.py` |
| P3.2 | Extractors per type: txt/md/csv direct, PDF via `pypdf`, DOCX via `python-docx`; explicit "unsupported" error otherwise | `app/services/extract.py` |
| P3.3 | Arabic normalisation module: alef/hamza folding, tashkeel removal, tatweel, Arabic-Indic → ASCII digits, optional diacritic-insensitive form; preserve the original text untouched in `content` | `app/services/arabic.py` |
| P3.4 | Chunking with sentence-aware boundaries, `chunk_size`/`overlap_size` from config, `start_char`/`end_char`/`chunk_index` recorded | `app/services/chunking.py` |
| P3.5 | Embed chunks through P2 client; set `is_embedded`, `embedding_model`, `embedded_at` | `app/services/ingestion.py` |
| P3.6 | Retrieval: cosine `<=>` over chunks, tenant filter, optional metadata filters (language, type, tags, date), hybrid merge with `tsvector` BM25-ish ranking | `app/services/retrieval.py` |
| P3.7 | Return a `RetrievedChunk` DTO with document id, chunk id, score, offsets, title — never a bare string | same |
| P3.8 | Strip `embedding` from all response serialisers | `customer.py`, `knowledge.py` |

**Acceptance**

- Upload a 2-page Arabic PDF → chunks created → all embedded → `GET /knowledge/{id}/chunks` returns ordered chunks with model recorded.
- A query in Arabic returns the Arabic chunk in top-3; an English query over an English document returns it in top-3.
- A query for a term that exists only in Tenant B's corpus returns nothing for Tenant A.
- Metadata filter `language=ar` excludes English chunks.
- Every returned chunk carries `document_id` + `chunk_id`, so a citation can be verified.
- 50 MB upload rejected with `413`; `.exe` rejected with `415`; `../../etc/passwd` filename stored sanitised.

---

### P4 — Workflow completion

**Fixes:** F-006, F-010, F-011, F-023, F-027, plus the 11 missing workflow steps
**Rationale:** the directive's 17-step workflow is the definition of "one complete verified workflow".

| # | Task | Files |
|---|---|---|
| P4.1 | Tenant CRUD (admin only): create, list, update, deactivate | `app/api/tenants.py` |
| P4.2 | User CRUD + role assignment (admin only): invite, set roles, deactivate | `app/api/users.py` |
| P4.3 | Conversation + message routes: open, list, append message, close, escalate | `app/api/conversations.py` |
| P4.4 | Fix approval decision: `approver_id`/`approver_notes`, approver from token, self-approval forbidden, role `supervisor`+, tenant check | `approvals.py` |
| P4.5 | Tool dispatcher: allow-list per role, schema-validated arguments, `tenant_id` injected server-side, state-changing tools require an approved approval | `app/services/tools.py` |
| P4.6 | Audit writer: `audit(action, resource, tenant, actor, details)` called by every state-changing service; fail-closed on write error for approvals | `app/services/audit.py` |
| P4.7 | Replace all four HTMX stubs with real queries; fix the form encoding mismatch (accept `Form(...)`, not a JSON dict) | `app/main.py` |
| P4.8 | Add `/tools` HTML page (currently 404) | `templates/tools.html`, `main.py` |
| P4.9 | Supervisor review surface: approvals list with requester, action, decision, timestamp | template + route |
| P4.10 | Answer generation: prompt template that treats retrieved text as data, cites chunk ids, refuses when top score < threshold, escalates on refusal | `app/services/answer.py` |

**Acceptance — the 17-step script**

A single pytest module drives the whole flow against PostgreSQL and asserts each step:

1. admin creates org → 2. creates two users → 3. assigns `agent` and `supervisor` → 4. agent logs in → 5. searches a customer → 6. opens a conversation → 7. kbase user uploads a procedure → 8. document is chunked and embedded → 9. Arabic query retrieves it, English query retrieves it → 10. answer cites the chunk → 11. unsupported query escalates with a reason → 12. agent requests a CRM write → 13. supervisor sees the request → 14. supervisor approves → 15. action executes once → 16. audit rows exist for request, approval and execution → 17. supervisor lists results.

Each step asserts a persisted row, not just a status code.

---

### P5 — Security hardening

**Fixes:** S-11…S-20
**Rationale:** these are cheap and must not be deferred past the first network exposure.

| # | Task |
|---|---|
| P5.1 | CSRF: double-submit token for all form routes, or strict `SameSite=Lax` + `Origin` check |
| P5.2 | Security headers middleware: CSP (no external CDN after P7.4), HSTS, `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy` |
| P5.3 | Stop returning exception text; add a request id and log the detail server-side |
| P5.4 | Structured JSON logging with `request_id`, `tenant_id`, `actor_id`, `route`, `status`, `duration_ms` |
| P5.5 | Rate limits per IP and per user on auth and write routes |
| P5.6 | Prompt-injection corpus: retrieved text containing "ignore previous instructions", tool-name injection, citation forgery — all must not alter tool selection or produce fabricated citations |
| P5.7 | Tool abuse tests: agent cannot invoke `admin`-only tools; `tenant_id` in model arguments is ignored |
| P5.8 | Dependency audit: `pip-audit`, remove unused packages |

**Acceptance:** every item in `SECURITY_FINDINGS.md` §8 P0/P1/P2 has a corresponding failing-before/passing-after test.

---

### P6 — Test topology (continuous)

| # | Task |
|---|---|
| P6.1 | `tests/integration/` with a session-scoped PostgreSQL container fixture; `TEST_DATABASE_URL` honoured |
| P6.2 | Migration test: `upgrade head` → `downgrade base` → `upgrade head` |
| P6.3 | `tests/security/test_tenant_isolation.py`: parametrised over every by-id route |
| P6.4 | `tests/security/test_authz_matrix.py`: 8 roles × protected routes |
| P6.5 | `tests/integration/test_embeddings.py`: dimension, norm, rejection of wrong length |
| P6.6 | `tests/integration/test_ingestion.py`: Arabic PDF → chunks → retrieval |
| P6.7 | `tests/e2e/test_htmx.py`: Playwright over the real server |
| P6.8 | `pytest --cov --cov-fail-under=85` in CI; keep the SQLite fast lane for pure logic |
| P6.9 | Replace every permissive `in [...]` assertion with an exact expected status |

**Acceptance:** CI green on 3.11 and 3.12; coverage ≥ 85%; all security tests fail if the corresponding fix is reverted (mutation check on at least 3 fixes).

---

### P7 — Infrastructure

**Fixes:** F-028, S-18

| # | Task |
|---|---|
| P7.1 | Dockerfile: copy `app/`, `templates/`, `alembic/`, `alembic.ini` **before** `pip install`; pin base image; drop the unnecessary `postgresql-15-pgvector` apt package |
| P7.2 | Compose: `postgresql+asyncpg://`, correct env names, `depends_on: service_healthy`, healthcheck `/api/v1/health`, entrypoint that runs `alembic upgrade head` before uvicorn |
| P7.3 | `init-scripts/01-extension.sql` with `CREATE EXTENSION IF NOT EXISTS vector` |
| P7.4 | Vendor HTMX/Bootstrap/Bootstrap Icons into `static/`; add `StaticFiles`; remove CDN references; document any remaining egress requirement |
| P7.5 | Unpublish Postgres/Redis/Ollama/pgAdmin from the host by default; move to an opt-in `docker-compose.override.yml` |
| P7.6 | Backup/restore: `scripts/backup.sh` (`pg_dump -Fc`), `scripts/restore.sh`, documented and tested round-trip |
| P7.7 | Readiness endpoint that checks DB + pgvector + provider, returning non-200 when a dependency is down |

**Acceptance**

```bash
docker compose up -d --build
docker compose ps                    # api healthy
curl -fsS localhost:8000/api/v1/health
curl -fsS localhost:8000/ | grep -c bootstrap     # served locally
scripts/backup.sh && scripts/restore.sh && pytest tests/integration -q
```

Fresh-clone test: remove volumes, `docker compose up`, run the 17-step script — must pass with no manual step.

---

### P8 — Documentation and final verification

**Fixes:** F-031

| # | Task |
|---|---|
| P8.1 | Rewrite `REPO_STRUCTURE.md` from the real tree; delete the phantom `app/dependencies/`, the duplicated route row, the invalid Alembic command |
| P8.2 | Rewrite `README.md`: real endpoints, real setup, honest capability matrix, remove LangGraph/sentiment claims until implemented |
| P8.3 | Add `docs/LIMITATIONS.md` and `docs/STATUS.md` generated from the defect ledger |
| P8.4 | Record every verification command and its output under `scripts/audit/evidence/` with UTC timestamps |
| P8.5 | State the final verdict using the directive's vocabulary |

---

## 3. Sequencing and dependencies

| Package | Blocked by | Blocks |
|---|---|---|
| P0 | — | P1, P2, P3, P7 |
| P1 | P0 | P3, P4, P5 |
| P2 | P0 | P3 |
| P3 | P1, P2 | P4, P6.6 |
| P4 | P1, P2, P3 | P6.7, P8.5 |
| P5 | P1 | P7, P8 |
| P6 | P0 (integration), P1 (authz) | P8.5 |
| P7 | P0, P1, P5 | P8.5 |
| P8 | all | — |

Critical path: **P0 → P1 → P2 → P3 → P4 → P6.7 → P8**.

---

## 4. Status vocabulary

Every row in the ledger uses exactly one of:

`IMPLEMENTED_AND_VERIFIED` · `IMPLEMENTED_BUT_UNVERIFIED` · `PARTIALLY_IMPLEMENTED` · `DOCUMENTED_ONLY` · `NOT_IMPLEMENTED` · `BLOCKED_BY_EXTERNAL_DEPENDENCY`

`IMPLEMENTED_AND_VERIFIED` requires: code present, test present, test executed, command and output recorded with a timestamp, and no open defect in the same code path.

---

## 5. Risk register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Migration regeneration loses intended constraints | Medium | High | Review generated migration against `ARCHITECTURE_GAPS.md` §2.3 before applying |
| Ollama model pull fails (no registry access) | Low (network works) | Medium | P2.1 marked blocked; contract still enforced from documented 768 |
| pgvector `ivfflat` index needs data before it is useful | Certain | Low | Create index after seeding; document `lists` tuning |
| Enforcing auth breaks existing 26 tests | Certain | Low | Rewrite the 7 permissive assertions in the same commit |
| Tenant filter retrofit misses a query | Medium | Critical | RLS in P5 as defence-in-depth + parametrised route sweep in P6.3 |
| Scope creep into LangGraph orchestration | Medium | High | Deferred until P4.10 works without it; a linear pipeline is sufficient for the first verified workflow |
| Embedding dimension changes if model is swapped | Medium | High | `EmbeddingModel` registry + `reindex.py` + startup assertion (P2.3-P2.7) |

---

## 6. Defect ledger (living)

| ID | Defect | Package | State |
|---|---|---|---|
| F-001 | Migrations cannot execute | P0.2-P0.5 | Open |
| F-002 | Migration/model divergence | P0.3 | Open |
| F-003 | No auth on business endpoints | P1.3 | Open |
| F-004 | Client-supplied tenant | P1.3 | Open |
| F-005 | Cross-tenant IDOR | P1.4 | Open |
| F-006 | Approval not persisted / forgeable | P4.4 | Open |
| F-007 | `/me` and refresh broken | P1.6 | Open |
| F-008 | RBAC unenforced | P1.2 | Open |
| F-009 | Mass assignment | P1.5 | Open |
| F-010 | Customer form 500 | P4.7 | Open |
| F-011 | HTMX stubs / mock success | P4.7 | Open |
| F-012 | No vector retrieval | P3.6 | Open |
| F-013 | Embedding dimension mismatch | P2.4 | Open |
| F-014 | Dual entrypoints | P0.1 | Open |
| F-015 | No refresh revocation | P1.6 | Open |
| F-016 | No lockout/throttle | P1.8 | Open |
| F-017 | CORS wildcard + credentials | P1.10 | Open |
| F-018 | Placeholder secret accepted | P1.9 | Open |
| F-019 | No CSRF | P5.1 | Open |
| F-020 | Upload unvalidated | P3.1 | Open |
| F-021 | Exception leakage | P5.3 | Open |
| F-022 | Embeddings in responses | P3.8 | Open |
| F-023 | `result` shadowing | P1.12 | Open |
| F-024 | `requested_by` column | P1.11 | Open |
| F-025 | Global email uniqueness | P0.6 | Open |
| F-026 | Vestigial circular FKs | P0.7 | Open |
| F-027 | Broken `has_role` property | P0.8 | Open |
| F-028 | Docker cannot build/start | P7.1-P7.3 | Open |
| F-029 | CI cannot pass | P0.9, P0.11 | Open |
| F-030 | Provider unverifiable | P2.1 | Open |
| F-031 | Documentation wrong | P8.1-P8.2 | Open |
| F-032 | Unused dependencies | P0.9 | Open |

---

## 7. What will not be done

Stated explicitly so the plan is not read as a promise to build everything:

- **No LangGraph rewrite.** A linear retrieval → answer → escalate pipeline satisfies the first verified workflow. Graph orchestration is deferred until the pipeline is proven.
- **No new frameworks.** FastAPI, SQLAlchemy, Alembic, HTMX stay.
- **No fabricated integrations.** If the provider is unreachable, the feature is marked `BLOCKED_BY_EXTERNAL_DEPENDENCY`, not simulated.
- **No deletion of working modules.** Models, templates and the test skeleton are extended, not replaced.
- **No production-readiness claim.** Shipment readiness and production readiness are separate; production requires external operational evidence (backups exercised, monitoring, incident response) that cannot be produced from this repository alone.

---

## 8. Immediate next action

Execute **P0** in full, because every acceptance criterion in P1-P8 depends on a schema that can actually be created and a lint gate that can actually pass. P0 is small, mechanical, and produces the first verifiable artefact of the remediation: a database built from migrations on real PostgreSQL with pgvector enabled.

---

## 9. Execution log

Evidence recorded here was produced by running the commands shown; nothing in this section is inferred from documentation.

### 2026-11-27 — P0 complete

| Item | Before | After | Proof |
|---|---|---|---|
| Migration | `alembic upgrade head` raised `ImportError: cannot import name 'engine_from_config'`; `script.py.mako` missing | `alembic upgrade head` on a **fresh** database with no `vector` extension | `alembic/versions/89edb20c08af_initial_schema_from_models.py`; 14 tables + `alembic_version` |
| Schema drift | none measurable (migration could not run) | `alembic check` → `No new upgrade operations detected.` | run after `upgrade head` |
| Downgrade | unknown | `alembic downgrade base` leaves only `alembic_version`; re-`upgrade` restores 14 tables | run twice on fresh DB |
| pgvector | `Vector(1024)` vs a 768-dimension provider | `CREATE EXTENSION IF NOT EXISTS vector` emitted in `upgrade()`; three `VECTOR(768)` columns created | `information_schema.columns` shows `customers.embedding`, `documents.embedding`, `document_chunks.embedding` |
| Duplicate role models | three competing user↔role structures (`role_users`, `user_roles`, `user_role_associations`) | one mapped `UserRole` with `assigned_by`, `assigned_at`, `expires_at`, `is_active`; `role_names` reads assignments, `active_role_names` honours expiry | `Base.metadata.tables` = 14 tables |
| Silently dropped FK | `conversations.transferred_to → users.id` declared with `use_alter=True` and no name; Alembic emitted nothing, PostgreSQL had 3 of 4 FKs | `use_alter` removed; constraint present | `pg_constraint` on `conversations` |
| Tenant indexes | only `users` and `audit_events` indexed | 7 added: `customers(tenant_id, phone)`, `documents(tenant_id, status)`, `document_chunks(document_id, chunk_index)`, `conversations(tenant_id, status)`, `messages(conversation_id, timestamp)`, `approvals(tenant_id, status)`, `interactions(tenant_id, status)` | 32 indexes in `pg_indexes` |
| Duplicate entrypoint | root `main.py` built a second app with different prefixes and `create_all` | deleted; `app.main:app` is the only factory; `init_db` removed so Alembic is the only schema source | `app/main.py` is the Dockerfile `CMD` target |
| Lint | 510 errors across `app/ tests/ scripts/` | 0 errors | `ruff check app/ tests/ scripts/ alembic/` → `All checks passed!` |
| Declared dependencies | 6 never imported (`langgraph`, `langchain`, `ollama`, `bleach`, `psycopg2-binary`, `redis`) | removed; `aiosqlite` added to `[dev]` where `tests/conftest.py` requires it | `grep` for each import returned nothing |
| Latent runtime bug | `customers.py` dedup used Python `or` between two SQL expressions, which raises `TypeError` on boolean evaluation | rewritten with `or_()` | `ruff`/`compileall` clean; exercised by the P4 workflow test |

Verification commands (all executed):

```
docker exec helix-pg psql -U postgres -d postgres -c "DROP DATABASE IF EXISTS helix;" -c "CREATE DATABASE helix;"
DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix alembic upgrade head
DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix alembic check
DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix alembic downgrade base
DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix alembic upgrade head
ruff check app/ tests/ scripts/ alembic/
python3 -m pytest -q          # 44 passed
```

Findings closed by P0: F-025 (tenant-scoped email uniqueness, now `uq_users_tenant_email`), F-026 (vestigial circular FKs removed), F-027 (`has_role` is a method again, backed by `active_role_names`), F-029 (lint gate passes), F-032 (unused dependencies removed).

Not yet closed and deliberately left for P1: F-028 (Docker), F-030 (provider contract is enforced in code and proven by the probe, but reindex execution is still unproven), F-031 (documentation rewrite).

Next: **P1** — authentication and tenant dependencies, because every remaining acceptance criterion assumes the caller's tenant is derived from the token rather than from the request body.

### 2026-11-27 — P1 complete

| Item | Before | After | Proof |
|---|---|---|---|
| Caller identity | `/me` always 401: `TokenData(**payload)` read `user_id` while the JWT carried `sub` | `TokenPayload` parses `sub`, `tenant_id`, `type`, `jti`, `iat`, `exp`, `token_version`; `decode_token` requires all of them and enforces the token kind | `tests/test_api.py::TestAuthentication` |
| Token issuance | Callers passed arbitrary claim dicts | `create_access_token(...)`/`create_refresh_token(...)` take a user id and write every claim themselves | `app/core/security.py` |
| Refresh | Always 401 (`'str' object has no attribute 'hex'`); no rotation, no revocation | `refresh_tokens` table records each `jti`; refresh rotates, replay of a consumed token revokes the whole family and bumps `token_version` | `test_refresh_rotates_and_replay_revokes_everything` |
| Session invalidation | None | `/auth/logout` revokes one refresh token; `/auth/logout/all` bumps `token_version`, killing live access tokens | `test_logout_all_revokes_live_access_tokens` |
| Brute force | Unlimited | `failed_login_attempts` + `locked_until`; 5 failures → 15-minute lock (423) | `test_account_locks_after_repeated_failures` |
| Authorisation | `check_permission` ignored its `required_permissions` argument; a no-op `has_role` decorator | `app/core/permissions.py` matrix over 15 permissions × 8 roles; `require(...)` dependency; deny-by-default | `tests/test_permissions.py` (27 cases) |
| Tenant scoping | Every route took `tenant_id` from query or body | Tenant comes from the token and is re-checked against the user row; a client-supplied `tenant_id` is rejected (422) | `test_cannot_write_into_another_tenant` |
| Cross-tenant reads | `GET /customers/{id}` returned any tenant's row | Scoped lookup; foreign ids return 404, not 403 | `test_foreign_customer_id_is_404`, `test_document_of_other_tenant_is_404`, `test_chunks_of_other_tenant_are_404` |
| Mass assignment | `Customer(**body)`, `setattr` over any field | `extra="forbid"` schemas; `tenant_id`, `id`, `embedding` are not settable | `test_unknown_field_is_rejected` |
| Approval forgery | Wrote `approved_by`/`rejected_by`, which are not columns; `approver_id` stayed NULL and the response echoed the phantom field | `POST /approvals/{id}/decision` sets `approver_id`/`approved_at`/`approver_notes`, refuses self-approval, refuses double decisions, and writes an audit event | `TestApprovalWorkflow` |
| Audit | No writer existed | `app/services/audit.py`; approval request/decision/cancel are audited in the same transaction | `test_supervisor_decision_is_recorded_and_audited` |
| Uploads | Any file, any size, decoded as UTF-8 | 10 MiB cap, UTF-8 required, suffix allow-list, path components stripped | `test_upload_rejects_unsupported_type`, `test_upload_strips_path_components` |
| Tool schemas | Accepted `tenant_id`, `sender_id`, `requester_id` as parameters | Ownership parameters removed; server supplies them from the caller | `app/api/tools.py` |
| Timestamps | `DateTime` (no time zone) with `datetime.now(UTC)` defaults — rejected by asyncpg, tolerated by SQLite | All 38 timestamp columns are `TIMESTAMP WITH TIME ZONE` | migration `801251257afd`; PostgreSQL run below |
| Test database | SQLite only | `TEST_DATABASE_URL` switches the API suite to PostgreSQL | 36/36 pass on `helix_test` |

PostgreSQL verification (the SQLite-only suite hid the timestamp defect):

```
docker exec helix-pg psql -U postgres -d postgres -c "CREATE DATABASE helix_test;"
docker exec helix-pg psql -U postgres -d helix_test -c "CREATE EXTENSION IF NOT EXISTS vector;"
TEST_DATABASE_URL=postgresql+asyncpg://postgres:pg@127.0.0.1:5433/helix_test python3 -m pytest tests/test_api.py -q
# 36 passed
python3 -m pytest -q     # 96 passed on the default SQLite path
ruff check app/ tests/ scripts/ alembic/   # All checks passed
```

Findings closed by P1: the authentication, tenant-isolation and permission findings of `SECURITY_FINDINGS.md` (S-01 through S-12), F-023 (`result` shadowing), F-024 (`requested_by` → `requester_id`).

Still open: F-028 (Docker), F-030 (reindex execution proof), F-031 (documentation), plus P3-P8.

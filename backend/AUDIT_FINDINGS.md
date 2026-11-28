# AUDIT FINDINGS

**Audit date:** 2026-11-27
**Scope:** every file under `Arabic Enterprise Contactcentre AI Platform/backend`
**Evidence:** `scripts/audit/evidence/phase1_runtime_probe.json` (19 probes, 15 failing), `pytest` output, `alembic upgrade head` output, `ruff check` output
**Severity scale:** S1 = blocks any deployment or corrupts data; S2 = security defect exploitable today; S3 = functional defect; S4 = maintainability/documentation.

---

## 0. Headline

The repository is a **well-structured skeleton with a convincing surface and almost no working interior**. It is not a degraded implementation of the advertised product; it is an interface layout whose data paths were never wired. Three independent facts establish this:

1. **The schema cannot be created.** `alembic upgrade head` raises `ImportError` before executing a single statement.
2. **The API has no authorization.** 13 of 19 runtime probes demonstrate unauthenticated or cross-tenant access succeeding.
3. **The UI never touches the database.** All four data-bearing HTMX routes return constants.

Line coverage of 71% is therefore misleading: the covered lines are ORM constructors and permissive status assertions.

---

## 1. Findings register

### F-001 — Migrations cannot execute (S1)

| | |
|---|---|
| Location | `alembic/env.py:8`, `:63-68`; `alembic/versions/20240101_000001_initial.py:141,182,343,349` |
| Evidence | `DATABASE_URL=sqlite+aiosqlite:////tmp/helix_probe.db .venv/bin/alembic upgrade head` → `ImportError: cannot import name 'engine_from_config' from 'sqlalchemy.ext.asyncio'` |
| Detail | Four independent faults: (a) wrong import source; (b) `env.py` imports `ApprovalStatus`/`ApprovalPriority`/`InteractionStatus`/`InteractionPriority` from `app.models`, which does not export them; (c) `postgresql.VECTOR` does not exist (`hasattr(postgresql, "VECTOR") is False`); (d) `CREATE INDEX CONCURRENTLY` cannot run inside the transaction Alembic opens. |
| Impact | No supported path exists from an empty database to a working schema. Any deployment either fails or falls back to `Base.metadata.create_all`, which produces a *different* schema. |
| Status | Open |

### F-002 — Migration schema diverges from ORM models in 7 of 12 tables (S1)

| | |
|---|---|
| Location | `alembic/versions/20240101_000001_initial.py` vs `app/models/*.py` |
| Detail | See `ARCHITECTURE_GAPS.md` §2 for the full column-by-column diff. The most damaging: `documents` has **no `embedding` column** and no `status`/`type`/`file_name`/`file_size`/`created_by`; `document_chunks` stores `content`/`content_ar`/`tokens`/`chunk_type` while the model reads `text`/`text_ar`/`text_en`/`chunk_size`/`overlap_size`/`is_embedded`/`embedding_model`; `audit_events` uses `user_id`/`user_agent`/`success`/`failure_reason` while the model uses `actor_id`/`actor_type`/`description`/`severity`/`category`/`occurred_at`; `customers` requires `name NOT NULL` and lacks `business_name`. |
| Impact | Even if F-001 were fixed, the application would fail on first query (`UndefinedColumn`) for documents, chunks, audit events and customers. |
| Status | Open |

### F-003 — No authorization on any business endpoint (S1)

| | |
|---|---|
| Location | `app/api/customers.py:40-198`, `app/api/knowledge.py:44-225`, `app/api/tools.py:186-306`, `app/api/approvals.py:31-171` |
| Evidence | Probe `UNAUTH_CUSTOMER_LIST` → `200` with 1 row, no `Authorization` header. Probe `CREATE_CUSTOMER_NO_AUTH` → `201`. |
| Detail | Only `GET /api/v1/me` declares `Depends(get_current_active_user)`. Every other route is anonymous. `check_permission` is imported but never invoked; `has_role` is a no-op decorator. |
| Impact | Complete unauthenticated read/write/delete of customer, knowledge, interaction and approval data. |
| Status | Open |

### F-004 — Tenant identity is supplied by the client (S1)

| | |
|---|---|
| Location | `app/api/customers.py:46,92`, `app/api/knowledge.py:50,70,130,149`, `app/api/approvals.py:39,79`, `app/main.py:97,108,120,134` |
| Evidence | Probe `CREATE_CUSTOMER_NO_AUTH` → `201`, response `tenant_id` equals the value supplied in the request body. |
| Detail | Tenant scope is a query parameter or body field in nine places. The JWT contains `tenant_id` but no handler reads it. |
| Impact | Any caller reads and writes any tenant's data by naming that tenant. UUIDs are not secrets. |
| Status | Open |

### F-005 — Cross-tenant object access by ID (S1)

| | |
|---|---|
| Location | `app/api/customers.py:71-83,159-198`, `app/api/knowledge.py:95-121,176-225`, `app/api/tools.py:270-306`, `app/api/approvals.py:58-70,95-171` |
| Evidence | Probe `IDOR_CUSTOMER_READ` → `200` returning a row whose `tenant_id` is Tenant B, requested with no tenant context. Probe `IDOR_DOCUMENT_READ` → `200`, title `"Tenant B secret"`. |
| Detail | Nine handlers filter by primary key only. `get_document_chunks` does not even verify the parent document exists or is visible. |
| Impact | Full horizontal privilege escalation across tenants on read, update and delete. |
| Status | Open |

### F-006 — Approval decision is not persisted, and anyone can approve (S1)

| | |
|---|---|
| Location | `app/api/approvals.py:95-150` vs `app/models/approval.py:60-63` |
| Evidence | Probe `CROSS_TENANT_APPROVE` → `200`; probe `APPROVAL_PERSISTENCE` → `{"status": "approved", "approver_id": null}`. |
| Detail | The handler writes `approved_by`, `approval_comment`, `rejected_by`, `rejected_at`, `rejection_reason`. The model defines `approver_id`, `approver_notes`. SQLAlchemy accepts unknown attributes on an instance, so the write silently evaporates; `to_dict()` reads `__dict__` and therefore *echoes the phantom field back*, making the response look correct. `approver_id` is taken from a query parameter. |
| Impact | The approval control — the platform's stated safety mechanism — records "approved" with no approver, no tenant check, no role check, and no separation between requester and approver. The audit trail is actively falsified. |
| Status | Open |

### F-007 — `/me` always returns 401; refresh always returns 401 (S1)

| | |
|---|---|
| Location | `app/api/auth.py:34-37,62-72,126-158` |
| Evidence | `ME_WITH_VALID_ACCESS_TOKEN` → `401 {"detail":"Could not validate credentials"}`. `REFRESH_FLOW_USABLE` → `401 {"detail":"Invalid refresh token: (builtins.AttributeError) 'str' object has no attribute 'hex'"}`. |
| Detail | `TokenData(**payload)` cannot read `sub`, so `user_id` is always `None`. Refresh compares a `str` subject to a `UUID` column. |
| Impact | No client can identify itself or renew a session. Any future authorization layer built on `get_current_user` inherits the failure. |
| Status | Open |

### F-008 — RBAC is not enforced anywhere (S1)

| | |
|---|---|
| Location | `app/core/security.py:73-103` |
| Detail | `has_role` returns the undecorated function. `check_permission` ignores `required_permissions`, grants everything to `admin`/`manager`/`superadmin`, and denies `supervisor`, `kbase`, `agent`, `auditor`, `viewer` unconditionally. It is never called. The JWT carries a `roles` claim that no dependency reads. |
| Impact | "8-role RBAC" is a table and a badge. A `viewer` and a `superadmin` have identical effective permissions: full anonymous access (F-003). |
| Status | Open |

### F-009 — Mass assignment on create and update (S2)

| | |
|---|---|
| Location | `app/api/customers.py:107-109,173-175`, `app/api/knowledge.py:136-138`, `app/api/tools.py:262`, `app/api/approvals.py:87` |
| Detail | `Customer(**request_body)`, `Document(**request_body)`, `Interaction(**request_body)`, `Approval(**request_body)`. `update_customer` iterates `customer_data` and `setattr`s anything except `id`, including `tenant_id` and `embedding`. |
| Impact | A caller can set `tenant_id` to move a record into another tenant, inject an arbitrary 1024-float embedding, set `is_active`, or forge approval status. |
| Status | Open |

### F-010 — `POST /api/v1/customers/create` returns 500 (S3)

| | |
|---|---|
| Location | `app/api/customers.py:117-156` |
| Evidence | Probe `CUSTOMER_FORM_CREATE` → `500`; traceback `TypeError: 'business_name_ar' is an invalid keyword argument for Customer`. |
| Detail | The handler passes `business_name_ar`, `business_name_en` and `notes`, none of which exist on the model. `REPO_STRUCTURE.md:103` documents this route as the customer form handler. |
| Impact | One of the two documented customer-creation paths is dead. |
| Status | Open |

### F-011 — All HTMX data routes are stubs (S1)

| | |
|---|---|
| Location | `app/main.py:96-141` |
| Evidence | `HTML_CUSTOMERS_LIST` → 200, no persisted row present. `HTML_KNOWLEDGE_SEARCH` → 200, fabricated string `محتوى تجريبي للبحث` returned. `HTML_CUSTOMER_CREATE` → 422. |
| Detail | `customers_list` passes `customers: []`. `knowledge_search_html` synthesises a result from the query string. `create_customer_html` accepts a JSON body (the form posts form-encoded → 422) and would return a static success fragment regardless. `upload_document_html` returns success without touching the database. |
| Impact | The product demo path is non-functional, and two routes emit **mock success responses for real operations**, which is the exact failure mode the directive forbids. |
| Status | Open |

### F-012 — No vector retrieval exists (S1)

| | |
|---|---|
| Location | `app/api/knowledge.py:66-92` |
| Detail | Search is `title ILIKE %q% OR title_ar ILIKE %q% OR content ILIKE %q%`. No embedding call, no `<=>`, no chunk lookup, no ranking, no `LIMIT` by score. `Document.embedding`, `DocumentChunk.embedding` and `Customer.embedding` are written by nothing and read by nothing. |
| Impact | The five "impressive capabilities" begin with "Real Arabic-first RAG". No part of RAG exists. |
| Status | Open |

### F-013 — Embedding dimension contract is wrong (S1, latent)

| | |
|---|---|
| Location | `app/models/customer.py:38`, `app/models/document.py:69,131`; `app/core/config.py:34-37` |
| Detail | Three columns are `Vector(1024)`. The configured model is `nomic-embed-text:latest`, i.e. `nomic-embed-text-v1.5`, whose published output is **768** dimensions (model card, "Adjusting Dimensionality" table: `nomic-embed-text-v1.5 · 8192 · 768`). pgvector rejects a 768-vector into a `vector(1024)` column with `expected 1024 dimensions, not 768`. |
| Impact | The moment an embedding writer is added, every insert fails. Because no writer exists, the defect is currently invisible — which is why the documentation's "1024" survived. |
| Status | Open — live provider probe BLOCKED (Ollama not running; see F-030) |

### F-014 — Two divergent application entrypoints (S2)

| | |
|---|---|
| Location | `app/main.py` vs `main.py` (repo root) |
| Detail | Root `main.py` mounts `customers_router` (already `prefix="/customers"`) at `/api/v1/customers` → `/api/v1/customers/customers`. Same for knowledge, tools, approvals. It also serves health at `/api/health` and calls `init_db()` (`create_all`) at startup, bypassing migrations. `README.md` and the Dockerfile disagree about which module is the application. |
| Impact | `uvicorn main:app` and `uvicorn app.main:app` expose different, mutually incompatible route tables; one of them creates schema outside migration control. |
| Status | Open |

### F-015 — Refresh rotation has no revocation (S2)

| | |
|---|---|
| Location | `app/api/auth.py:126-158` |
| Detail | Rotation issues a new pair but nothing invalidates the old refresh token: no `jti`, no store, no `token_version` on `User`. Refresh token is accepted as a query parameter, so it is logged by proxies and browser history. |
| Impact | A captured refresh token remains usable for its full 7 days, even after the legitimate user refreshes. |
| Status | Open |

### F-016 — No login throttling or account lockout (S2)

| | |
|---|---|
| Location | `app/api/auth.py:88-123`; `app/models/user.py:42-43` |
| Detail | `failed_login_attempts` and `locked_until` are never read or written. `REDIS_URL` is configured and unused. |
| Impact | Unbounded online password guessing; the lockout columns give a false impression of protection. |
| Status | Open |

### F-017 — CORS is wildcard with credentials (S2)

| | |
|---|---|
| Location | `app/main.py:52-60` and again `:159-167` (middleware registered twice); `app/core/config.py:78-83` |
| Detail | `allow_origins=["*"]` together with `allow_credentials=True`. Starlette will echo the request origin in that combination, so any site can make credentialed cross-origin calls. The configured `BACKEND_CORS_ORIGINS` list is ignored. |
| Impact | Cross-site request forgery against any future cookie-based session; violates the configured allow-list. |
| Status | Open |

### F-018 — Placeholder secret accepted in production (S1)

| | |
|---|---|
| Location | `app/core/config.py:44-47`; `.env.example:13`; `docker-compose.yml:43` |
| Detail | `SECRET_KEY` defaults to `"change-this-in-production"`; compose passes the same literal as a fallback. No startup validation rejects it, no length check, no environment gate. `ENVIRONMENT` defaults to `development` and nothing branches on it. |
| Impact | A deployment that forgets to set the key signs JWTs with a public string; anyone can mint a `superadmin` token. |
| Status | Open |

### F-019 — No CSRF protection on state-changing routes (S2)

| | |
|---|---|
| Location | `app/main.py:107-141`, `templates/modals/new-customer.html`, `templates/modals/new-document.html` |
| Detail | Four POST routes accept form submissions with no token, no `Origin`/`Sec-Fetch-Site` check, and no authentication. |
| Impact | Trivial cross-site form submission against an operator's browser. |
| Status | Open |

### F-020 — Upload pipeline has no validation (S2)

| | |
|---|---|
| Location | `app/api/knowledge.py:146-173` |
| Detail | `await file.read()` with no size cap; no extension or MIME allow-list server-side; no magic-byte check; no virus scan hook; filename stored verbatim; content decoded as UTF-8 for PDF/DOCX/XLSX which the UI explicitly offers; `created_by` never set. |
| Impact | Memory exhaustion by large upload, stored mojibake, and an unvalidated filename that will become a path-traversal risk as soon as files are written to disk. |
| Status | Open |

### F-021 — Internal error details leak to clients (S3)

| | |
|---|---|
| Location | `app/api/auth.py:157-158`, `app/api/health.py:38-43` |
| Detail | `detail=f"Invalid refresh token: {str(e)}"` returns SQLAlchemy statement text and driver exceptions to the caller. The health endpoint returns `str(e)` including connection strings in some drivers. |
| Impact | Schema and infrastructure disclosure; aids targeted exploitation. |
| Status | Open |

### F-022 — Embeddings serialised in every API response (S2)

| | |
|---|---|
| Location | `app/models/customer.py:65-79`, `app/api/knowledge.py:30-41` |
| Detail | `to_dict()` copies every non-underscore attribute, including `embedding` (1024 floats). No route excludes it. |
| Impact | Multi-megabyte responses for list endpoints, and disclosure of vectors that permit approximate reconstruction of indexed text. |
| Status | Open |

### F-023 — `update_interaction_status` writes a `Result` object into a JSON column (S3)

| | |
|---|---|
| Location | `app/api/tools.py:285-306` |
| Detail | The function parameter `result: Optional[str]` is shadowed by `result = await session.execute(...)`. The subsequent `if result:` is always truthy, so `interaction.result` is assigned the `CursorResult`. |
| Impact | 500 on commit for any status update, or corrupt JSON if the driver coerces it. |
| Status | Open |

### F-024 — `list_approvals` filters a non-existent column (S3)

| | |
|---|---|
| Location | `app/api/approvals.py:37,49` |
| Detail | `Approval.requested_by` does not exist; the column is `requester_id`. Supplying the filter raises `AttributeError` → 500. |
| Status | Open |

### F-025 — Email uniqueness is global, not tenant-scoped (S2)

| | |
|---|---|
| Location | `app/models/user.py:35`; `alembic/versions/...:79,389` |
| Detail | `email` carries `unique=True` at column level. The migration *also* adds `uq_users_tenant_email`, so the intended per-tenant uniqueness is contradicted by the global constraint. |
| Impact | Two tenants cannot both have `admin@company.com`; a cross-tenant existence oracle is exposed through login error behaviour. |
| Status | Open |

### F-026 — Vestigial circular foreign keys on `User` (S3)

| | |
|---|---|
| Location | `app/models/user.py:44-58` |
| Detail | `conversation_id → conversations.id`, `sender_id → messages.id`, plus `approver_id`/`requester_id`/`agent_id` self-references. These duplicate columns owned by other tables and force `use_alter=True` in the DDL. |
| Impact | Fragile table creation order, ambiguous ORM joins, and columns that will silently drift from their real owners. |
| Status | Open |

### F-027 — `has_role` property cannot be used (S3)

| | |
|---|---|
| Location | `app/models/user.py:93-96` |
| Detail | `@property def has_role(self, role_name)` — accessing `user.has_role` raises `TypeError: has_role() missing 1 required positional argument`. |
| Status | Open |

### F-028 — Docker image cannot build or start (S1)

| | |
|---|---|
| Location | `Dockerfile:26-37,59`; `docker-compose.yml:41,56,62` |
| Detail | (a) `pip install -e .` runs before `COPY app/`, so setuptools finds no package → build fails. (b) `templates/` is never copied, so every HTML route raises `TemplateNotFound` in the container even if the build is repaired. (c) Compose passes `postgresql://` (psycopg2) to `create_async_engine`, which requires `postgresql+asyncpg://` → `InvalidRequestError` at import. (d) `./init-scripts` is mounted but does not exist, so `CREATE EXTENSION vector` never runs. (e) Healthcheck targets `/health` → 404. (f) `REFRESH_TOKEN_EXPIRE_MINUTES` and `OLLAMA_MODEL` are passed under names the settings object does not read. |
| Impact | `docker compose up` cannot produce a running stack. No build was attempted as part of this audit beyond static verification, because (a) is deterministic. |
| Status | Open |

### F-029 — CI cannot pass (S3)

| | |
|---|---|
| Location | `.github/workflows/ci.yml:20-37`; `pyproject.toml:38-48` |
| Evidence | `python3 -m ruff check app/ tests/` → **466 errors**. Tests import `aiosqlite`, which is absent from `[dev]`. |
| Impact | The README badge reports a red pipeline; the project has no working quality gate. |
| Status | Open |

### F-030 — Embedding provider unverifiable (S2)

| | |
|---|---|
| Location | `app/core/config.py:29-41` |
| Evidence | `curl -s -m 3 http://localhost:11434/api/tags` → empty (connection refused). No client code exists to call it. |
| Detail | The configured provider is not reachable in this environment, and there is no code path that would call it even if it were. Live dimensionality verification is therefore impossible here. |
| Impact | Phase 2's "query the actual configured provider" step is blocked; the contract must be enforced at runtime instead of assumed. |
| Status | Open — BLOCKED_BY_EXTERNAL_DEPENDENCY |

### F-031 — Documentation contradicts the code and itself (S4)

| | |
|---|---|
| Location | `README.md`, `REPO_STRUCTURE.md` |
| Detail | Endpoint paths (`/api/v1/auth/token` vs `/api/v1/token`), a route that does not exist (`/api/v1/tools/{tool_id}/execute`), health prefix ("No Prefix" vs `/api/v1`), customer model fields that do not exist (`business_name_ar`, `business_name_en`), a listed `app/dependencies/` directory that is absent, a duplicated route row, an invalid Alembic command, and "Phase 1 Complete" / "Frontend Complete" claims. Full list in Phase 10. |
| Impact | An engineer following the documentation cannot start the system. |
| Status | Open |

### F-032 — Advertised dependencies are unused (S4)

| | |
|---|---|
| Location | `pyproject.toml:27-30` |
| Detail | `langgraph`, `langchain`, `ollama` are declared; `grep -r "langgraph\|langchain\|import ollama" app/` returns nothing. `bleach` is declared and unused. `redis` is absent from dependencies entirely while `REDIS_URL` is configured. |
| Impact | Inflated install footprint, misleading architecture claims, and no XSS sanitiser despite shipping one. |
| Status | Open |

---

## 2. Runtime probe results

Executed by `python3 scripts/audit/phase1_probe.py` against `app.main:app` with an in-memory SQLite schema.

| # | Probe | Observed | Verdict |
|---|---|---|---|
| 1 | `UNAUTH_CUSTOMER_LIST` | 200, 1 row, no credentials | FAIL |
| 2 | `IDOR_CUSTOMER_READ` | 200, foreign tenant row | FAIL |
| 3 | `IDOR_DOCUMENT_READ` | 200, `"Tenant B secret"` | FAIL |
| 4 | `CROSS_TENANT_APPROVE` | 200, foreign approval approved | FAIL |
| 5 | `APPROVAL_MODEL_FIELD_MISMATCH` | phantom columns | FAIL |
| 6 | `CUSTOMER_FORM_CREATE` | 500 `TypeError` | FAIL |
| 7 | `CREATE_CUSTOMER_NO_AUTH` | 201, body-chosen tenant | FAIL |
| 8 | `LOGIN` | 200, tokens issued | PASS |
| 9 | `ME_WITH_VALID_ACCESS_TOKEN` | 401 | FAIL |
| 10 | `REFRESH_TOKEN_AS_ACCESS` | 401 (only because of the `sub` bug) | PASS* |
| 11 | `REFRESH_ROTATION_REPLAY` | 401 / 401 | PASS* |
| 12 | `REFRESH_FLOW_USABLE` | 401 `AttributeError` | FAIL |
| 13 | `HTML_CUSTOMERS_LIST` | 200, no rows | FAIL |
| 14 | `HTML_KNOWLEDGE_SEARCH` | 200, fixture string | FAIL |
| 15 | `HTML_CUSTOMER_CREATE` | 422 | FAIL |
| 16 | `NAV_TOOLS_PAGE` | 404 | FAIL |
| 17 | `HEALTH_PATHS` | `/api/v1/health` 200, `/health` 404 | PASS |
| 18 | `SEMANTIC_SEARCH` | `ILIKE` only | FAIL |
| 19 | `APPROVAL_PERSISTENCE` | `status=approved`, `approver_id=NULL` | FAIL |

\* Passes for the wrong reason. `REFRESH_TOKEN_AS_ACCESS` is only blocked because `get_current_user` cannot resolve any token; once F-007 is fixed, the absence of a `type == "access"` check becomes an active vulnerability. Both must be re-tested after remediation, not counted as passing.

**Totals: 19 probes, 15 FAIL, 4 PASS.**

---

## 3. Defects that are worse than they look

Three findings deserve emphasis because they defeat the platform's stated value proposition rather than merely breaking a screen:

1. **F-006 (approval).** The product's safety story is "controlled AI tool execution with human approval and a verifiable audit trail". The approval endpoint returns `200` with `"status": "approved"` while persisting `approver_id = NULL`. A supervisor reviewing the UI would see an approved action with no approver, and the audit trail would record an action nobody authorised. This is worse than a 500, because it produces plausible-looking evidence.
2. **F-011 (mock success).** `POST /knowledge/upload` and `POST /customers/create` return success fragments for operations that never happen. Combined with the empty customer table, the system shows an operator "saved successfully" and then shows nothing saved. That is the failure mode the directive names explicitly.
3. **F-013 (dimension).** The documentation asserts 1024 dimensions in four places. The configured model emits 768. Because no code writes vectors, the mismatch has never raised an error, so the claim survived review. It is a latent guaranteed failure on the first real ingestion.

---

## 4. What is genuinely sound

Recorded so remediation does not discard working material:

| Component | Why it is sound |
|---|---|
| ORM model breadth | 12 models with sensible Arabic columns, enums, timestamps, relationships, JSON metadata. The domain model is a reasonable starting point. |
| Role hierarchy | 8 roles with explicit hierarchy values, verified against `Role.ROLES`. |
| JWT plumbing | HS256 encode/decode, `type` claim separation, expiring tokens. Correct structure, wrong subject handling. |
| Password hashing | `passlib` bcrypt via `CryptContext` with `deprecated="auto"`. Correct primitive. |
| Async data layer | `create_async_engine` + `AsyncSession` + dependency-injected session. Correct pattern, consistently applied. |
| HTMX templates | RTL layout, Bootstrap 5 modals, `htmx:afterSwap` modal handling, toast helper, Arabic labels. Reusable as-is once routes return real data. |
| Test harness shape | `ASGITransport` + dependency override + SQLite `StaticPool` is the right skeleton to extend to PostgreSQL. |
| Route ordering fix | `/search` declared before `/{document_id}` in `knowledge.py:66,95` — a real bug already solved. |
| Non-root container user | `useradd -m -u 1000 appuser` + `USER appuser` in `Dockerfile:20,43`. |

---

## 5. Findings to fix before any feature work

Dependency order is enforced because these defects mask one another:

1. **F-001 + F-002** — without a runnable, model-faithful schema, no other verification is meaningful.
2. **F-003 + F-004 + F-005** — every later test would otherwise be written against an insecure baseline and encode the wrong contract.
3. **F-006 + F-009** — mass assignment and the phantom approver would corrupt the very audit evidence used to prove the rest.
4. **F-013 + F-030** — the dimension contract must be enforced at runtime before ingestion exists, or ingestion will silently fail on first use.
5. **F-028 + F-029** — a reproducible environment and a real quality gate are prerequisites for "dated machine-verifiable evidence".

`IMPLEMENTATION_REMEDIATION_PLAN.md` sequences these into work packages with acceptance criteria.

---

## 6. P3/P4 findings (2026-11-27)

Found by execution during the P3 build, not by reading.

| ID | Finding | Evidence | Status |
| --- | --- | --- | --- |
| F-031 | `default=datetime.now(UTC)` was a value, not a callable, so every row in nine tables shared the import-time timestamp. Message ordering was unstable and audit times were meaningless. | `tests/test_answers.py` initially saw `['ai','customer']` for messages created in the opposite order. | Fixed: all 19 occurrences now use `lambda: datetime.now(UTC)`. |
| F-032 | `document_chunks` had no `tenant_id`, so a vector query could only filter by joining `documents`. The requirement is that tenant filtering happens before ranking, not at presentation. | Migration `bd9d409a79f2` adds and backfills `tenant_id`, then makes it NOT NULL. | Fixed; retrieval filters `DocumentChunk.tenant_id` in SQL. |
| F-033 | Embedding provenance was stored per row but never aggregated or checked, so a provider version change would be silent. | No `embedding_models` table existed. | Fixed: `4a149c34597c` adds the registry; `register_contract` detects version/dimension changes. |
| F-034 | Unsupported and ambiguous queries are **not refused**. Vector search always returns chunks, and the 0.25 evidence threshold accepts unrelated text. | RAG eval: `unsupported` and `ambiguous` behaviour accuracy = 0.0 over 16 examples. | **Resolved 2026-11-27.** Independent gate in `app/services/answerability.py`; 0 false answers on the 66 must-not-answer cases (holdout 0/31). `unsupported` and `ambiguous` now 1.0. Cost: 40/108 false escalations, 32 of them F-035/F-036. See `IMPLEMENTATION_STATUS.md` §7. |
| F-035 | English recall is 0.4615 versus Arabic 0.9880. The Arabic corpus and `nomic-embed-text` cross-lingual weakness both contribute. | `scripts/eval/results/rag_eval_after_lexical_fix.json`, by language. Lexical-arm fix raised Arabic recall but left English unchanged. | **Open.** Candidate: bilingual query expansion or a multilingual embedder benchmark. |
| F-036 | Queries about the old 30-day policy do not retrieve the current 14-day policy in the top five. The expired row is correctly excluded, but the replacement is not surfaced. | RAG eval: `outdated` recall = 0.5 over 4 examples. | **Partly resolved 2026-11-27.** Effective-from/to, forward supersession and current/historical filtering implemented in SQL before ranking; a current-policy query can no longer cite an expired or superseded version (11 temporal tests). Still open: automatic detection of a historical question from free text, and query expansion across policy vocabulary. See `IMPLEMENTATION_STATUS.md` §8. |
| F-037 | P4 is incomplete: no typed tool registry, no approval parameter binding, no HTMX handlers, no 19-step journey. | `IMPLEMENTATION_STATUS.md` §5. | **Resolved through B5 on 2026-11-27.** B3: 8 typed tools, strict allowlist, deterministic dispatcher, permissions/tenant/audit (`IMPLEMENTATION_STATUS.md` §9). B4: approval-bound execution with fingerprint, expiry, replay guard, self-approval refusal and before/after values (§10). B5: authenticated HTMX surface with CSRF and escaped output (§11). B6: the 19-step journey runs against PostgreSQL (`tests/test_journey.py`, `IMPLEMENTATION_STATUS.md` §12). Remaining: B7 test layers and Part C security hardening. |

The first three were correctness defects and are fixed with tests. The last four
are measured capability gaps and are reported, not hidden.


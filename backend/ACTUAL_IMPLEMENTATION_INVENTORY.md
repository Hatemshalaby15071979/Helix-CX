# ACTUAL_IMPLEMENTATION_INVENTORY

**Repository:** `Arabic Enterprise Contactcentre AI Platform/backend`
**Audit date:** 2026-11-27
**Audited commit state:** no VCS metadata present (`git rev-parse` fails at and above the repository root)
**Runtime used for evidence:** Python 3.14.4, FastAPI 0.165.0 (venv) / 0.162.0 (system), SQLAlchemy 2.1.x
**Evidence file:** `scripts/audit/evidence/phase1_runtime_probe.json`
**Method:** every file in the repository was read; every status below is derived from source inspection plus executed code. No status is derived from `REPO_STRUCTURE.md` or `README.md`.

---

## 0. Inventory summary

| Metric | Value |
|---|---|
| Python source files (`app/`, `alembic/`, `tests/`) | 33 |
| Python LOC | 3,455 |
| Template LOC | 421 |
| Migrations present | 1 (revision `20240101_000001`) |
| Migrations successfully executed | **0** |
| Test functions | 26 |
| Tests executed | 26 |
| Tests passing | 26 |
| Tests asserting a security property | **0** |
| Line coverage (statement, SQLite) | 71% |
| Runtime probes executed | 19 |
| Runtime probes failing | **15** |

Status distribution:

| Status | Count |
|---|---|
| IMPLEMENTED_AND_VERIFIED | 2 |
| IMPLEMENTED_BUT_UNVERIFIED | 1 |
| PARTIALLY_IMPLEMENTED | 12 |
| DOCUMENTED_ONLY | 5 |
| NOT_IMPLEMENTED | 14 |
| BLOCKED_BY_EXTERNAL_DEPENDENCY | 1 |

---

## 1. Feature inventory

Legend for **Test result**: `PASS` = executed and asserted a meaningful property; `WEAK` = executed but the assertion cannot fail for the defect in question; `NONE` = no test exists.

### 1.1 Application bootstrap

| Field | Value |
|---|---|
| Source | `app/main.py` (167 lines), `main.py` (repo root, 118 lines) |
| Implementation | Two independent FastAPI applications. `app/main.py` is the one referenced by the Dockerfile (`app.main:app`). Root `main.py` builds a second app with different prefixes and calls `init_db()` (`Base.metadata.create_all`) on startup. |
| Endpoint | n/a |
| Models | n/a |
| Tests | `tests/test_api.py` imports `app.main:app` only |
| Test result | WEAK |
| Remaining defects | Root `main.py` double-prefixes routers (`customers_router` already carries `prefix="/customers"` and is mounted again at `/api/v1/customers`, yielding `/api/v1/customers/customers`). Two entrypoints with divergent route tables and divergent schema strategy (`create_all` vs Alembic). |
| Status | PARTIALLY_IMPLEMENTED |

### 1.2 Health endpoints

| Field | Value |
|---|---|
| Source | `app/api/health.py:16-44` |
| Implementation | `GET /api/v1/health` returns a static dict. `GET /api/v1/health/database` executes `SELECT tenant.id LIMIT 1`. |
| Endpoint | `GET /api/v1/health`, `GET /api/v1/health/database` |
| Models | `Tenant` |
| Tests | `TestHealthEndpoint::test_health_check` |
| Test result | PASS (probe `HEALTH_PATHS`: 200) |
| Remaining defects | `/health/database` returns HTTP 200 with `status: unhealthy` on failure, so orchestrators treat it as healthy. Docker healthcheck and `docker-compose.yml` target `/health` (404). No readiness/liveness separation. |
| Status | IMPLEMENTED_AND_VERIFIED |

### 1.3 Tenant model

| Field | Value |
|---|---|
| Source | `app/models/tenant.py` |
| Implementation | ORM model only. No tenant CRUD endpoint exists anywhere. |
| Endpoint | none |
| Models | `Tenant` |
| Tests | `TestTenantModel::test_tenant_create`, `::test_tenant_query` |
| Test result | PASS (trivial) |
| Remaining defects | Workflow step 1 of the directive ("administrator creates an organization") has no interface. Migration defines `tenants.phone`, model does not. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.4 User model

| Field | Value |
|---|---|
| Source | `app/models/user.py` |
| Implementation | Model with `tenant_id`, `email`, `password_hash`, lockout counters, JSON preferences. |
| Endpoint | none (no user CRUD) |
| Models | `User`, `role_users` |
| Tests | `TestUserModel::test_user_create`, `::test_user_to_dict` |
| Test result | PASS |
| Remaining defects | `email` is globally `unique=True` (line 35), not tenant-scoped. Five vestigial FK columns (`conversation_id`, `approver_id`, `requester_id`, `agent_id`, `sender_id`, lines 44-58) create circular dependencies with `use_alter=True`. `has_role` is declared `@property` but takes an argument (lines 93-96), so it raises `TypeError` when accessed. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.5 Role and permission definitions

| Field | Value |
|---|---|
| Source | `app/models/role.py` |
| Implementation | `Role.ROLES` dict with 8 roles and hierarchy 100→10; `Permission` model; two association tables (`permission_roles`, `role_users`) plus two overlapping association models (`UserRole`, `UserRoleAssociation`). |
| Endpoint | none (no role assignment API) |
| Models | `Role`, `Permission`, `UserRole`, `UserRoleAssociation` |
| Tests | `TestRoleModel::test_role_definitions_exist`, `::test_role_hierarchy`, `TestRBACRelationships::*` |
| Test result | PASS (values verified: superadmin 100 … viewer 10) |
| Remaining defects | Roles are global, not per-tenant. `UserRole` and `UserRoleAssociation` are redundant. No API to assign a role to a user, so workflow step 3 has no interface. |
| Status | IMPLEMENTED_AND_VERIFIED |

### 1.6 RBAC enforcement

| Field | Value |
|---|---|
| Source | `app/core/security.py:73-103` |
| Implementation | `has_role()` decorator returns a wrapper that calls the function unchanged. `check_permission()` ignores its `required_permissions` argument and returns `True` for any user holding `admin`, `manager`, or `superadmin`, `False` otherwise. |
| Endpoint | none (never wired to a route) |
| Models | n/a |
| Tests | none |
| Test result | NONE |
| Remaining defects | Both helpers are dead code. `check_permission` is imported by `customers.py:14` and `knowledge.py:13` but never called. There is no dependency that resolves roles per request. |
| Status | DOCUMENTED_ONLY |

### 1.7 Authentication — login

| Field | Value |
|---|---|
| Source | `app/api/auth.py:88-123` |
| Implementation | OAuth2 password form → `SELECT User WHERE email = :username` → `verify_password` → issue HS256 access (30 min) and refresh (7 day) JWTs. No tenant filter on the email lookup. |
| Endpoint | `POST /api/v1/token` (README and `REPO_STRUCTURE.md` document `/api/v1/auth/token`) |
| Models | `User` |
| Tests | `TestAuthEndpoints::test_login_success` (mocks `verify_password`), `::test_login_failure` |
| Test result | WEAK (success path is only exercised with a patched verifier) |
| Remaining defects | `oauth2_scheme` advertises `tokenUrl="/api/tenant/v1/auth/token"` (`auth.py:24`), a path that does not exist. No `is_active` check. No lockout enforcement despite `failed_login_attempts`/`locked_until`. No rate limiting. Login does not update `last_login`. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.8 Authentication — current user (`/me`)

| Field | Value |
|---|---|
| Source | `app/api/auth.py:51-78, 161-170` |
| Implementation | Decodes JWT, builds `TokenData(**payload)`, then looks up the user. |
| Endpoint | `GET /api/v1/me` |
| Models | `User` |
| Tests | none |
| Test result | NONE |
| Remaining defects | **Endpoint always returns 401.** The JWT payload carries `sub`; `TokenData` declares `user_id`. Pydantic drops the unknown key, so `user_id is None` and the handler raises. Probe `ME_WITH_VALID_ACCESS_TOKEN` → 401 with a freshly issued, valid token. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.9 Authentication — refresh

| Field | Value |
|---|---|
| Source | `app/api/auth.py:126-158` |
| Implementation | Decodes refresh JWT, checks `type == "refresh"`, looks up the user, issues a new pair. |
| Endpoint | `POST /api/v1/token/refresh?refresh_token=…` (token travels in the query string) |
| Models | `User` |
| Tests | none |
| Test result | NONE |
| Remaining defects | **Refresh is unusable.** `payload["sub"]` is a `str` compared against a `UUID` column → `AttributeError: 'str' object has no attribute 'hex'` → 401 (probe `REFRESH_FLOW_USABLE`). No rotation ledger, no `jti`, no revocation, so replay protection does not exist even if lookup were fixed. Tokens in query strings land in access logs. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.10 Token revocation / session invalidation

| Field | Value |
|---|---|
| Source | none |
| Implementation | No denylist, no session table, no `jti`, no logout endpoint. |
| Endpoint | none |
| Models | none |
| Tests | none |
| Test result | NONE |
| Remaining defects | A stolen access token is valid for its full 30 minutes; a stolen refresh token for 7 days. Role changes do not invalidate existing tokens because roles are baked into the access token at issue time. |
| Status | NOT_IMPLEMENTED |

### 1.11 Account lockout and login rate limiting

| Field | Value |
|---|---|
| Source | `app/models/user.py:42-43` (columns only) |
| Implementation | Columns exist; no code reads or writes them. `REDIS_URL` is configured and never used. |
| Endpoint | none |
| Models | `User` |
| Tests | none |
| Test result | NONE |
| Remaining defects | Unlimited password guessing against `POST /api/v1/token`. |
| Status | DOCUMENTED_ONLY |

### 1.12 Customer API (JSON)

| Field | Value |
|---|---|
| Source | `app/api/customers.py:40-198` |
| Implementation | List (with `ILIKE` search), read by id, create, create-form, update, delete. |
| Endpoint | `GET/POST /api/v1/customers`, `POST /api/v1/customers/create`, `GET/PUT/DELETE /api/v1/customers/{id}` |
| Models | `Customer` |
| Tests | `TestCustomerEndpoints::test_create_customer`, `::test_list_customers`, `TestCustomerModel::*` |
| Test result | WEAK (`assert status_code in [200, 201, 400, 401, 403]`) |
| Remaining defects | No authentication. Tenant is a client-supplied query parameter or body field. `get/update/delete` filter by `id` only → cross-tenant read/write/delete. `update_customer` sets any attribute except `id`, so a caller can reassign `tenant_id`. `create_customer` forwards the request body into `Customer(**kwargs)` (mass assignment). `to_dict()` serialises the 1024-float `embedding` on every read. `create_customer_form` passes non-existent columns and returns 500. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.13 Customer creation via HTMX form

| Field | Value |
|---|---|
| Source | `app/main.py:107-116`, `templates/modals/new-customer.html` |
| Implementation | Route accepts a JSON body parameter (`customer_data: dict = None`) but the form posts `application/x-www-form-urlencoded`; the handler ignores the payload and returns a static success fragment. |
| Endpoint | `POST /customers/create` |
| Models | none touched |
| Tests | none |
| Test result | NONE |
| Remaining defects | Probe `HTML_CUSTOMER_CREATE` → **422** (FastAPI expects a JSON body). The "success" fragment is unreachable from the form and would be a fabricated success if reached. |
| Status | NOT_IMPLEMENTED |

### 1.14 Customer list via HTMX

| Field | Value |
|---|---|
| Source | `app/main.py:96-104` |
| Implementation | Renders `fragments/customers-table.html` with `customers: []` hardcoded. |
| Endpoint | `GET /customers/list` |
| Models | none |
| Tests | none |
| Test result | NONE |
| Remaining defects | Probe `HTML_CUSTOMERS_LIST` → 200 but never contains a persisted row. Tenant comes from the query string with a hardcoded default UUID. Unauthenticated. |
| Status | NOT_IMPLEMENTED |

### 1.15 Knowledge base API

| Field | Value |
|---|---|
| Source | `app/api/knowledge.py:44-225` |
| Implementation | List, keyword search (`ILIKE`), read, chunks read, create, upload, update, delete. |
| Endpoint | `GET/POST /api/v1/knowledge`, `GET /api/v1/knowledge/search`, `GET/PUT/DELETE /api/v1/knowledge/{id}`, `GET /api/v1/knowledge/{id}/chunks`, `POST /api/v1/knowledge/upload` |
| Models | `Document`, `DocumentChunk` |
| Tests | `TestDocumentEndpoints::*`, `TestArabicSupport::test_search_with_arabic_text` |
| Test result | WEAK |
| Remaining defects | No authentication; read/update/delete/chunks are not tenant-scoped. Mass assignment on create. Search is substring matching, not retrieval. `document_to_dict` serialises `embedding`. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.16 Document upload

| Field | Value |
|---|---|
| Source | `app/api/knowledge.py:146-173` |
| Implementation | Reads the whole file into memory, decodes as UTF-8 with replacement, truncates to 10,000 characters, inserts a `Document` row with `status="draft"`. |
| Endpoint | `POST /api/v1/knowledge/upload` |
| Models | `Document` |
| Tests | none |
| Test result | NONE |
| Remaining defects | No size limit before `await file.read()`. No extension or MIME allow-list (the HTML `accept` attribute is client-side only). Binary formats (PDF/DOCX/XLSX, all offered by the form) are decoded as UTF-8 → mojibake stored as content. No checksum, no duplicate detection, no tenant verification, no authorship record (`created_by` never set). |
| Status | PARTIALLY_IMPLEMENTED |

### 1.17 Document ingestion and chunking

| Field | Value |
|---|---|
| Source | none |
| Implementation | `DocumentChunk` model and `chunk_size`/`overlap_size` columns exist. No code creates a chunk. |
| Endpoint | none |
| Models | `DocumentChunk` |
| Tests | `TestDocumentModel::test_document_chunk_create` (creates a chunk by hand) |
| Test result | WEAK (proves the table, not the pipeline) |
| Remaining defects | Workflow steps 7-8 ("upload a procedure", "process the document") are not implemented beyond storing a row. |
| Status | NOT_IMPLEMENTED |

### 1.18 Embedding generation

| Field | Value |
|---|---|
| Source | none. `OLLAMA_BASE_URL`, `EMBEDDING_MODEL`, `CHAT_MODEL` exist in `app/core/config.py:29-41` and are never read. |
| Implementation | none |
| Endpoint | none |
| Models | `Customer.embedding`, `Document.embedding`, `DocumentChunk.embedding` all `Vector(1024)` |
| Tests | none |
| Test result | NONE |
| Remaining defects | No embedding client, no batching, no retry, no model-version recording. `Vector(1024)` does not match the configured model's 768 dimensions (see Phase 2). |
| Status | DOCUMENTED_ONLY |

### 1.19 Vector similarity search / RAG retrieval

| Field | Value |
|---|---|
| Source | none |
| Implementation | `knowledge.py:73-92` performs `ILIKE '%query%'` over `title`, `title_ar`, `content`. No embedding, no `<=>` operator, no `ORDER BY distance`, no chunk-level retrieval. |
| Endpoint | `GET /api/v1/knowledge/search` |
| Models | `Document` (chunks unused) |
| Tests | `TestArabicSupport::test_search_with_arabic_text` |
| Test result | WEAK (asserts `status in [200, 401, 400]`) |
| Remaining defects | Probe `SEMANTIC_SEARCH` → FAIL. Workflow steps 9-10 ("Arabic and English queries retrieve relevant evidence", "evidence-grounded answers") have no implementation. |
| Status | NOT_IMPLEMENTED |

### 1.20 Answer generation / LLM integration

| Field | Value |
|---|---|
| Source | none |
| Implementation | `langgraph`, `langchain`, `ollama` are declared in `pyproject.toml:27-30` and imported nowhere. No conversation endpoint, no message endpoint, no prompt template, no model client. |
| Endpoint | none |
| Models | `Conversation`, `Message` |
| Tests | `mock_ollama_client` fixture in `conftest.py:220-226` is never used by any test |
| Test result | NONE |
| Remaining defects | Escalation (step 11), citation, refusal gates, prompt-injection defence — all absent. |
| Status | DOCUMENTED_ONLY |

### 1.21 Arabic language engineering

| Field | Value |
|---|---|
| Source | none. Arabic appears only as data: `title_ar`, `content_ar`, `text_ar`, `arabic_text`, `description_ar`, and Arabic UI strings in templates. |
| Implementation | No normalisation (alef/hamza folding, tashkeel removal, tatweel, Arabic-Indic digits), no tokenisation, no dialect handling, no language detection. |
| Endpoint | none |
| Models | n/a |
| Tests | `TestArabicSupport::test_search_with_arabic_text` (one substring search) |
| Test result | WEAK |
| Remaining defects | Dialect performance is unmeasurable because no retrieval exists. |
| Status | NOT_IMPLEMENTED |

### 1.22 Tool registry

| Field | Value |
|---|---|
| Source | `app/api/tools.py:31-183` |
| Implementation | Static `TOOL_DEFINITIONS` dict with 6 JSON-Schema-ish definitions (`knowledge_search`, `customer_lookup`, `conversation_history`, `send_message`, `create_approval`, `audit_interaction`). |
| Endpoint | `GET /api/v1/tools`, `GET /api/v1/tools/{tool_name}` |
| Models | none |
| Tests | none (covered incidentally by line coverage only) |
| Test result | NONE |
| Remaining defects | The navbar links to `/tools`, which has no HTML route → 404 (probe `NAV_TOOLS_PAGE`). |
| Status | IMPLEMENTED_BUT_UNVERIFIED |

### 1.23 Tool execution

| Field | Value |
|---|---|
| Source | none. `README.md:128` documents `POST /api/v1/tools/{tool_id}/execute`; no such route exists. |
| Implementation | none |
| Endpoint | none |
| Models | none |
| Tests | none |
| Test result | NONE |
| Remaining defects | No dispatcher, no parameter validation, no allow-list, no approval gate, no execution audit. Workflow steps 12-15 have no implementation. |
| Status | NOT_IMPLEMENTED |

### 1.24 Interaction tracking API

| Field | Value |
|---|---|
| Source | `app/api/tools.py:200-306` |
| Implementation | List (optional filters), search, create (mass assignment), read by id, update status. |
| Endpoint | `GET/POST /api/v1/tools/interactions`, `GET /api/v1/tools/interactions/{id}`, `PUT /api/v1/tools/interactions/{id}/status` |
| Models | `Interaction` |
| Tests | none |
| Test result | NONE |
| Remaining defects | `list_interactions` returns every tenant's rows when `tenant_id` is omitted. `update_interaction_status` rebinds the `result` parameter to the SQLAlchemy `Result` object, then writes that object into `interaction.result` (JSON column) → serialisation failure or garbage. No auth. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.25 Approval request creation

| Field | Value |
|---|---|
| Source | `app/api/approvals.py:31-92` |
| Implementation | List by tenant (query param), read by id, create with `status="pending"` default. |
| Endpoint | `GET/POST /api/v1/approvals`, `GET /api/v1/approvals/{id}` |
| Models | `Approval` |
| Tests | none |
| Test result | NONE |
| Remaining defects | No auth. `list_approvals` filters on `Approval.requested_by`, which is not a column (the column is `requester_id`) → `AttributeError` when `requested_by` is supplied. Create accepts arbitrary body fields. No audit event is written. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.26 Approval decision (approve / reject)

| Field | Value |
|---|---|
| Source | `app/api/approvals.py:95-150` |
| Implementation | Sets `status`, writes `approved_by`/`approval_comment` (approve) or `rejected_by`/`rejected_at`/`rejection_reason` (reject). |
| Endpoint | `POST /api/v1/approvals/{id}/approve`, `POST /api/v1/approvals/{id}/reject` |
| Models | `Approval` |
| Tests | none |
| Test result | NONE |
| Remaining defects | **The approver is never persisted.** `approved_by` is not a column; SQLAlchemy accepts it as a transient attribute, so the response looks correct while `approver_id` stays `NULL`. Probe `APPROVAL_PERSISTENCE`: `status='approved'`, `approver_id=None`. `approver_id` is a client-supplied query parameter, so any caller can approve any tenant's request as any user. Reject has the same defect plus three non-existent columns. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.27 Audit trail

| Field | Value |
|---|---|
| Source | `app/models/audit_event.py` |
| Implementation | Model with tenant, actor, action, resource, severity, IP, indexes. |
| Endpoint | none |
| Models | `AuditEvent` |
| Tests | none |
| Test result | NONE |
| Remaining defects | Zero writes. No service, no middleware, no hook on login, approval, tool use, or data mutation. Workflow step 16 ("audit event is recorded") is unimplemented. `AuditEvent` is imported by `alembic/env.py` only. |
| Status | DOCUMENTED_ONLY |

### 1.28 Conversation and message handling

| Field | Value |
|---|---|
| Source | `app/models/conversation.py`, `app/models/message.py` |
| Implementation | Models only. No router, no service. |
| Endpoint | none |
| Models | `Conversation`, `Message` |
| Tests | none |
| Test result | NONE |
| Remaining defects | Workflow steps 6 ("agent opens a customer conversation") and 17 ("supervisor reviews operational results") have no interface. |
| Status | NOT_IMPLEMENTED |

### 1.29 HTMX frontend

| Field | Value |
|---|---|
| Source | `app/main.py:66-141`, `templates/**` (10 files, 421 lines) |
| Implementation | Dashboard, customers page, knowledge page, two modals, four fragments. RTL layout, Bootstrap 5, HTMX 1.9.6. |
| Endpoint | `GET /`, `/customers`, `/knowledge`, `/customers/new`, `/knowledge/new`, `/customers/list`, `/knowledge/search`, `POST /customers/create`, `POST /knowledge/upload` |
| Models | none reached |
| Tests | none |
| Test result | NONE |
| Remaining defects | Every data-bearing route is a stub (see 1.13, 1.14, 1.30). No authentication, no CSRF token, no error surface beyond `alert()`. The dashboard's "recent conversations" panel is static text. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.30 HTMX knowledge search and upload fragments

| Field | Value |
|---|---|
| Source | `app/main.py:119-141` |
| Implementation | Search returns one fabricated row (`"محتوى تجريبي للبحث"`); upload returns a success fragment without storing anything. |
| Endpoint | `GET /knowledge/search`, `POST /knowledge/upload` |
| Models | none |
| Tests | none |
| Test result | NONE |
| Remaining defects | Probe `HTML_KNOWLEDGE_SEARCH` confirms the fixture string is returned for any query. This is a mock success response presented as a real feature. |
| Status | NOT_IMPLEMENTED |

### 1.31 Database migrations

| Field | Value |
|---|---|
| Source | `alembic/env.py`, `alembic/versions/20240101_000001_initial.py`, `alembic.ini` |
| Implementation | One migration intended to create the whole schema. |
| Endpoint | n/a |
| Models | all |
| Tests | none |
| Test result | NONE |
| Remaining defects | **Cannot run.** (a) `alembic/env.py:8` imports `engine_from_config` from `sqlalchemy.ext.asyncio`, which does not export it → `ImportError` before any migration executes. (b) `env.py:63-68` imports `ApprovalStatus`, `ApprovalPriority`, `InteractionStatus`, `InteractionPriority` from `app.models`, which does not export them. (c) `postgresql.VECTOR` does not exist in SQLAlchemy. (d) `CREATE INDEX CONCURRENTLY` is illegal inside Alembic's transaction. (e) The schema it describes diverges from the models in 7 of 12 tables (see `ARCHITECTURE_GAPS.md` §2). (f) `downgrade()` calls `op.drop_index` on a unique constraint. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.32 Docker / Compose

| Field | Value |
|---|---|
| Source | `Dockerfile` (61 lines), `docker-compose.yml` (122 lines) |
| Implementation | Multi-service compose: Postgres+pgvector, API, Redis, Ollama, pgAdmin. Non-root `appuser`. |
| Endpoint | n/a |
| Models | n/a |
| Tests | none executed |
| Test result | NONE |
| Remaining defects | Never built or started during this audit; four independent build/start blockers are documented in `ARCHITECTURE_GAPS.md` §6 (`pip install -e .` before `app/` is copied; `templates/` never copied; sync `postgresql://` URL passed to `create_async_engine`; missing `init-scripts/` mount source). |
| Status | PARTIALLY_IMPLEMENTED |

### 1.33 CI pipeline

| Field | Value |
|---|---|
| Source | `.github/workflows/ci.yml` |
| Implementation | Matrix 3.11-3.13: install `.[dev]`, `pytest`, `ruff check`, `ruff format --check`. |
| Endpoint | n/a |
| Models | n/a |
| Tests | n/a |
| Test result | NOT EXECUTED on GitHub (no VCS metadata locally) |
| Remaining defects | Two deterministic failures: `aiosqlite` is required by the tests but absent from `[dev]`; `ruff check app/ tests/` reports **466 errors** locally. The badge in `README.md` therefore reports a failing pipeline. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.34 Test suite

| Field | Value |
|---|---|
| Source | `tests/conftest.py`, `tests/test_api.py`, `tests/test_models.py` |
| Implementation | 26 tests over SQLite in-memory. |
| Endpoint | covered: health, token, customers list/create, knowledge list/create/search |
| Models | all models instantiated |
| Tests | 26 |
| Test result | 26 passed in 0.66 s; 71% statement coverage |
| Remaining defects | No PostgreSQL, no pgvector, no migration test, no authz test, no tenant-isolation test, no upload test, no approval test, no audit test, no browser test. Assertions are permissive enough to pass against the broken behaviour documented above. Full analysis in `TEST_COVERAGE_ASSESSMENT.md`. |
| Status | PARTIALLY_IMPLEMENTED |

### 1.35 Redis / caching / session store

| Field | Value |
|---|---|
| Source | `app/core/config.py:24-27` (config only), `docker-compose.yml:68-78` (service) |
| Implementation | Declared, never imported. |
| Endpoint | none |
| Models | none |
| Tests | none |
| Test result | NONE |
| Remaining defects | No cache, no rate-limit counter, no session or revocation store. |
| Status | DOCUMENTED_ONLY |

### 1.36 PostgreSQL Row-Level Security

| Field | Value |
|---|---|
| Source | none |
| Implementation | No `ROW LEVEL SECURITY`, no policies, no `SET LOCAL app.tenant_id`, no restricted application role. |
| Endpoint | n/a |
| Models | n/a |
| Tests | none |
| Test result | NONE |
| Remaining defects | Tenant isolation depends entirely on hand-written predicates, most of which are missing. |
| Status | NOT_IMPLEMENTED |

### 1.37 Ollama provider integration

| Field | Value |
|---|---|
| Source | `app/core/config.py:29-41` |
| Implementation | Base URL and model names configured; no client, no health probe, no dimension probe. |
| Endpoint | none |
| Models | n/a |
| Tests | `mock_ollama_client` fixture, unused |
| Test result | NONE |
| Remaining defects | Provider reachability cannot be asserted. During this audit `http://localhost:11434/api/tags` returned nothing (connection refused), so live dimension verification is blocked. |
| Status | BLOCKED_BY_EXTERNAL_DEPENDENCY |

### 1.38 Offline / on-prem frontend assets

| Field | Value |
|---|---|
| Source | `templates/base.html:7-9, 41` |
| Implementation | HTMX from `unpkg.com`; Bootstrap CSS/JS and Bootstrap Icons from `cdn.jsdelivr.net`. |
| Endpoint | n/a |
| Models | n/a |
| Tests | none |
| Test result | NONE |
| Remaining defects | An air-gapped deployment renders an unstyled page with no HTMX behaviour, and the UI fails silently. No vendored assets, no documented network requirement. |
| Status | NOT_IMPLEMENTED |

### 1.39 LangGraph orchestration and sentiment analytics

| Field | Value |
|---|---|
| Source | `README.md:19-20, 55`, `pyproject.toml:27-30` |
| Implementation | none |
| Endpoint | none |
| Models | n/a |
| Tests | none |
| Test result | NONE |
| Remaining defects | Advertised in the README as a core capability. No import, no graph, no node, no state. |
| Status | DOCUMENTED_ONLY |

---

## 2. Advertised-vs-actual matrix

| Advertised claim | Source of claim | Actual | Status |
|---|---|---|---|
| Multi-tenant SaaS architecture | README:17 | Tenant column exists; no enforcement, no tenant CRUD | PARTIALLY_IMPLEMENTED |
| RBAC with 8 roles | README:151-162 | Role table and hierarchy exist; enforcement is dead code | PARTIALLY_IMPLEMENTED |
| RAG-powered knowledge base | README:18 | No embeddings, no chunks, no vector query | NOT_IMPLEMENTED |
| Arabic NLP support | README:18 | Arabic columns and UI strings only | NOT_IMPLEMENTED |
| LangGraph orchestration | README:19 | Dependency declared, never imported | DOCUMENTED_ONLY |
| Real-time conversation analytics with sentiment | README:20 | No conversation endpoint, no sentiment code | DOCUMENTED_ONLY |
| HTMX admin frontend | README:21 | Renders; every data route is a stub | PARTIALLY_IMPLEMENTED |
| OAuth2 + JWT auth | README:56 | Login issues tokens; `/me` and refresh are broken | PARTIALLY_IMPLEMENTED |
| `POST /api/v1/auth/token` | README:114 | Actual path is `/api/v1/token` | DOCUMENTED_ONLY |
| `POST /api/v1/tools/{tool_id}/execute` | README:128 | Route does not exist | DOCUMENTED_ONLY |
| `POST /api/v1/knowledge` uploads "RAG-enabled" | README:124 | Stores a truncated text row; no RAG | PARTIALLY_IMPLEMENTED |
| PostgreSQL 15 + pgvector | README:54 | Models declare `Vector(1024)`; migrations cannot run; no vector query | PARTIALLY_IMPLEMENTED |
| Docker deployment | README:95-103 | Build and startup blocked (see ARCHITECTURE_GAPS §6) | PARTIALLY_IMPLEMENTED |
| Migration-managed schema | README:88-89, REPO_STRUCTURE:464-472 | `alembic upgrade head` raises ImportError | NOT_IMPLEMENTED |
| "Phase 1 Complete" | README:170 | Core authz, tenant scoping, migrations and audit are absent | PARTIALLY_IMPLEMENTED |
| Frontend "Complete" | REPO_STRUCTURE:5, 90-124 | Data routes return fixtures or empty lists | PARTIALLY_IMPLEMENTED |
| 1024-dim embeddings | REPO_STRUCTURE:133, 540-542 | Configured model emits 768; no vectors written | DOCUMENTED_ONLY |
| 26-test suite proves behaviour | CI badge | Tests pass but assert permissive status sets | PARTIALLY_IMPLEMENTED |

---

## 3. Verification commands used

```bash
# Source inventory
find . -path ./.venv -prune -o -type f -print | grep -v __pycache__ | sort
wc -l app/*.py app/*/*.py alembic/env.py alembic/versions/*.py tests/*.py templates/*.html templates/*/*.html

# Test execution and coverage
python3 -m pytest -v --no-header -p no:cacheprovider
python3 -m pytest --cov=app --cov-report=term-missing -q -p no:cacheprovider

# Migration execution
DATABASE_URL="sqlite+aiosqlite:////tmp/helix_probe.db" .venv/bin/alembic upgrade head

# Lint (CI parity)
python3 -m ruff check app/ tests/

# Runtime behaviour
python3 scripts/audit/phase1_probe.py

# Provider reachability
curl -s -m 3 http://localhost:11434/api/tags
```

Observed outputs are recorded in `AUDIT_FINDINGS.md` and `scripts/audit/evidence/phase1_runtime_probe.json`.

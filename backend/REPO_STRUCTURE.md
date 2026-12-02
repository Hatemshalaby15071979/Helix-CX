# 📁 Repository Structure Documentation
## Arabic Enterprise Contact Centre AI Platform (Helix-CX) - Source of Truth

**Generated:** 2026-11-27  
**Status:** Engineering acceptance green (2026-12-02) | HTMX Frontend Complete | **Production deployment: NO-GO**  
**Python Version:** 3.11+ | **FastAPI Version:** 0.110+  
**Database:** PostgreSQL 16+ with pgvector extension

> The product overview, honest status and external release gates live in the
> root [`README.md`](../README.md) and
> [`docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](../docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md).
> This file is the detailed file and data-model reference; its structure chart
> predates later phases where the revision note at the bottom says so.

---

## 🎯 Overview

Helix-CX is a modern contact centre AI platform designed for Arabic language enterprises. This document serves as the definitive reference for the repository structure, file locations, workflows, and data models.

---

## 🗺️ Project Structure Chart

```
backend/
├── 📋 Root Configuration Files
│   ├── README.md                    # Backend notes (project overview: ../README.md)
│   ├── REPO_STRUCTURE.md            # THIS FILE - Complete structure reference
│   ├── .env.example                 # Environment variables template
│   ├── alembic/                     # Database migrations
│   │   ├── env.py                   # Alembic configuration
│   │   └── versions/                # Migration scripts
│   └── docker-compose.yml           # Docker services configuration
│
├── 🏗️ Application Package (app/)
│   ├── __init__.py
│   ├── main.py                      # FastAPI application entry point
│   ├── db/                          # Database configuration
│   │   ├── __init__.py               # Async engine & session management
│   │
│   ├── core/                        # Core application logic
│   │   ├── __init__.py
│   │   ├── config.py               # Pydantic Settings configuration
│   │   └── security.py             # JWT, password hashing, RBAC
│   │
│   ├── models/                      # SQLAlchemy 2.0 data models
│   │   ├── __init__.py             # Model exports
│   │   ├── tenant.py               # Multi-tenancy model
│   │   ├── user.py                 # User model with role associations
│   │   ├── role.py                 # RBAC roles & permissions
│   │   ├── customer.py             # Customer model with pgvector embedding
│   │   ├── document.py             # Document & DocumentChunk models
│   │   ├── conversation.py         # Conversation tracking
│   │   ├── message.py              # Message history
│   │   ├── approval.py             # Approval workflows
│   │   ├── audit_event.py          # Audit logging
│   │   └── interaction.py          # Agent-tool interactions
│   │
│   ├── api/                         # API route handlers
│   │   ├── __init__.py
│   │   ├── health.py               # Health check endpoints
│   │   ├── auth.py                 # Authentication endpoints
│   │   ├── customers.py            # Customer CRUD operations
│   │   ├── knowledge.py            # Knowledge base operations
│   │   ├── tools.py                # Tool definitions & execution
│   │   └── approvals.py            # Approval workflow endpoints
│   │
│   └── dependencies/                # Dependency injection (future)
│
├── 🌐 Templates Package (templates/)
│   ├── base.html                    # Root layout with RTL support
│   ├── index.html                   # Dashboard page
│   ├── customers.html               # Customers list page
│   └── knowledge.html               # Knowledge base page
│   │
│   ├── modals/                      # Modal content templates
│   │   ├── new-customer.html       # Customer creation form
│   │   └── new-document.html       # Document upload form
│   │
│   └── fragments/                   # HTMX dynamic content fragments
│       ├── customers-table.html    # Customers table fragment
│       ├── customer-success.html   # Success indicator
│       ├── document-success.html   # Upload success
│       └── knowledge-search.html   # Search results
│
└── 🧪 Tests Package (tests/)
    ├── __init__.py
    ├── conftest.py                 # Pytest configuration & fixtures
    ├── test_api.py                 # API endpoint tests
    └── test_models.py              # Model unit tests
```

---

## 🔌 HTMX Frontend Implementation

### HTML Routes (Server-side)

| Route | Method | Template | Purpose |
|-------|--------|----------|---------|
| `/` | GET | `index.html` | Main dashboard |
| `/customers` | GET | `customers.html` | Customer list page |
| `/knowledge` | GET | `knowledge.html` | Knowledge base page |
| `/customers/new` | GET | `modals/new-customer.html` | New customer modal content |
| `/knowledge/new` | GET | `modals/new-document.html` | New document modal content |
| `/customers/list` | GET | `fragments/customers-table.html` | HTMX table fragment |
| `/knowledge/search` | GET | `fragments/knowledge-search.html` | HTMX search results |
| `/customers/create` | POST | `fragments/customer-success.html` | Customer form handler |
| `/knowledge/upload` | POST | `fragments/document-success.html` | Document upload handler |

### HTMX Attributes Used

- `hx-get` - GET requests for modal content and search
- `hx-post` - POST requests for form submissions
- `hx-target` - Target element for response content (`#modal-content`, `#search-results`)
- `hx-swap` - Content insertion strategy (`outerHTML`, `innerHTML`)
- `hx-trigger` - Event triggers (`click`, `submit`, `delay:500ms`)
- `hx-on` - Event handlers (`htmx:responseError`, `htmx:exception`)

### Key Integration Features

- **RTL Support:** `dir="rtl"` in `html` element for Arabic layout
- **Bootstrap 5:** CDN-loaded with JS bundle for modal API
- **HTMX:** v1.9.6 loaded from unpkg
- **Bootstrap Icons:** CDN for all icons
- **Toast Notifications:** `showToast(message, type)` helper in `base.html`
- **Auto-modal:** `htmx:afterSwap` event shows modal when content loads to `#modal-content`

---

## 🗄️ Database Models Reference

### Model Relationship Diagram

```
Tenant (1) ────< Customer (M)
     │               │
     │               └──[pgvector 1024-dim embedding]
     │
Tenant (1) ────< User (M)
     │              │
     │              └── User ───< UserRole ──── Role (M)
     │                           └──> Permission (M)
     │
Tenant (1) ────< Document (M) ──── DocumentChunk (M)
     │              │                 │
     │              │                 └──[pgvector embedding]
     │              │
     │              └──[Arabic: title_ar, content_ar]
     │
Tenant (1) ────< Conversation (M)
     │              │
     │              └── Conversation ───< Message (M)
     │
Tenant (1) ────< Approval (M)
     │
Tenant (1) ────< Interaction (M)
     │              │
     │              └── Agent-Tool execution tracking
     │
Tenant (1) ────< AuditEvent (M)
```

### Core Models

#### Tenant Model (`app/models/tenant.py`)
```python
id: UUID (PK)
name: str
email: str | None
domain: str | None (unique)
settings: dict (JSON)
is_active: bool
created_at: datetime
updated_at: datetime

# Relationships:
- users: list[User]
- customers: list[Customer]
- documents: list[Document]
- conversations: list[Conversation]
- approvals: list[Approval]
- audit_events: list[AuditEvent]
- interactions: list[Interaction]
```

#### User Model (`app/models/user.py`)
```python
id: UUID (PK)
tenant_id: UUID (FK → tenants.id)
email: str (unique within tenant)
password_hash: str
full_name: str
is_active: bool
is_verified: bool
created_at: datetime
last_login: datetime | None
failed_login_attempts: int
locked_until: datetime | None
preferences: dict
settings: dict

# Relationships:
- tenant: Tenant
- roles: list[Role] (via role_users_table)
- user_roles: list[UserRole]
- conversations: list[Conversation]
- sent_messages: list[Message]
- requested_approvals: list[Approval]
- approved_approvals: list[Approval]
- interactions: list[Interaction]
- audit_events: list[AuditEvent]
```

#### Role Model (`app/models/role.py`)
```python
# 8 System Roles (Hierarchy 100-10):
ROLES = {
    "superadmin": {"hierarchy": 100},  # Full system access
    "admin": {"hierarchy": 90},         # Organization admin
    "manager": {"hierarchy": 80},     # Team manager
    "supervisor": {"hierarchy": 70},   # Customer service supervisor
    "kbase": {"hierarchy": 60},       # Knowledge base editor
    "agent": {"hierarchy": 50},        # Customer service agent
    "auditor": {"hierarchy": 40},      # System auditor
    "viewer": {"hierarchy": 10},       # Read-only access
}

id: UUID (PK)
name: str (unique)
description: str | None
is_system_role: bool
is_active: bool
hierarchy: int
created_at: datetime

# Relationships:
- permissions: list[Permission]
- users: list[User]
```

#### Customer Model (`app/models/customer.py`)
```python
id: UUID (PK)
tenant_id: UUID (FK → tenants.id)
name: str | None
business_name: str (Arabic preferred for display)
business_name_ar: str (Arabic name field)
business_name_en: str | None (English name field)
email: str | None
phone: str | None
first_name: str | None
last_name: str | None
is_active: bool

# Arabic-specific fields:
- No separate Arabic fields; business_name stores Arabic name

# RAG embedding:
- embedding: Vector(1024) | None (multilingual)

# Metadata:
- customer_type: str (individual, business, VIP)
- industry: str | None
- loyalty_tier: str | None (bronze, silver, gold, platinum)
- preferred_language: str (ar, en)
- preferred_channel: str
- status: str (active, inactive, blocked)
- tags: list[str]

# Relationships:
- tenant: Tenant
- conversations: list[Conversation]
```

#### Document Model (`app/models/document.py`)
```python
id: UUID (PK)
tenant_id: UUID (FK → tenants.id)
title: str
title_ar: str | None          # Arabic title
content: str
content_ar: str | None        # Arabic content
content_en: str | None        # English content
embedding: Vector(1024) | None

# Metadata:
- type: str (article, faq, manual, policy, procedure, email_template, report)
- source: str (uploaded, crawled, generated, manual)
- language: str (ar, en, mixed)
- status: str (draft, published, archived, deleted)
- file_name: str | None
- file_size: int | None
- file_type: str | None
- tags: list[str]
- categories: list[str]
- version: int
- created_by: UUID | None

# Relationships:
- tenant: Tenant
- chunks: list[DocumentChunk]
- creator: User
```

#### DocumentChunk Model (`app/models/document.py`)
```python
id: UUID (PK)
document_id: UUID (FK → documents.id)
text: str
text_ar: str | None
text_en: str | None
embedding: Vector(1024) | None
chunk_index: int
chunk_size: int (default 512)
overlap_size: int (default 64)
is_embedded: bool
embedding_model: str | None
```

---

## 🔌 API Routes Reference

### API Version: v1 (Prefix: `/api/v1`)

#### Health Endpoints (No Prefix)
| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/health` | Basic health check |
| GET | `/health/database` | Database connectivity check |

#### Authentication Routes
| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/auth/token` | OAuth2 password login |
| POST | `/auth/token/refresh` | Refresh access token |
| GET | `/auth/me` | Get current user info |
| GET | `/auth/roles` | List available roles |

#### Customer Routes (`/customers`)
| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/` | List customers (paginated, searchable) |
| GET | `/{customer_id}` | Get specific customer |
| POST | `/` | Create new customer (JSON) |
| POST | `/create` | Create customer (form data) |
| PUT | `/{customer_id}` | Update customer |
| DELETE | `/{customer_id}` | Delete customer |

#### Knowledge Base Routes (`/knowledge`)
| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/` | List documents (paginated) |
| GET | `/search` | Search documents by keywords |
| GET | `/{document_id}` | Get specific document |
| GET | `/{document_id}/chunks` | Get document chunks |
| POST | `/` | Create new document |
| POST | `/upload` | Upload document with file |
| PUT | `/{document_id}` | Update document |
| DELETE | `/{document_id}` | Delete document |
| GET | `/{document_id}/chunks` | Get chunks for RAG retrieval |

#### Tools Routes (`/tools`)
| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/` | List available tools |
| POST | `/{tool_id}` | Execute a tool |
| GET | `/{tool_id}/history` | Get execution history |

#### Approvals Routes (`/approvals`)
| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/` | List approvals |
| POST | `/` | Request approval |
| PUT | `/{approval_id}` | Update approval status |
| GET | `/{approval_id}/history` | Get approval history |

---

## ⚙️ Configuration

### Environment Variables (`.env`)
```env
# Database
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/aiccp

# Redis (sessions, caching)
REDIS_URL=redis://localhost:6379/0

# Ollama LLM
OLLAMA_BASE_URL=http://localhost:11434
EMBEDDING_MODEL=nomic-embed-text:latest
CHAT_MODEL=llama3:latest

# Security
SECRET_KEY=change-this-in-production
ACCESS_TOKEN_EXPIRE_MINUTES=30
REFRESH_TOKEN_EXPIRE_DAYS=7

# Tenant
DEFAULT_TENANT_ID=00000000-0000-0000-0000-000000000001

# Environment
ENVIRONMENT=development
DEBUG=true

# API
API_V1_STR=/api/v1
PROJECT_NAME=AICCP

# CORS (development)
BACKEND_CORS_ORIGINS=http://localhost,http://localhost:3000
```

---

## 🧪 Testing Workflow

### Test Structure
```
tests/
├── conftest.py          # Shared fixtures
├── test_api.py          # API endpoint tests
└── test_models.py       # Model unit tests
```

### Running Tests
```bash
# Run all tests
pytest -v

# Run with coverage
pytest --cov=app --cov-report=html

# Run specific test file
pytest tests/test_api.py -v

# Run with specific tenant
TENANT_ID=00000000-0000-0000-0000-000000000001 pytest -v
```

### Test Fixtures (Key Fixtures)
- `test_engine_fixture` - In-memory SQLite for tests
- `api_db_session` - Async database session
- `test_tenant_for_api` - Test tenant with UUID
- `test_user_for_api` - Test user with roles
- `test_role_for_api` - Role objects for RBAC tests
- `test_customer_for_api` - Test customer records

---

## 🚀 Development Workflow

### 1. Environment Setup
```bash
# Create virtual environment
python -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -e .[dev]

# Configure environment
cp .env.example .env
# Edit .env with your configuration
```

### 2. Database Setup
```bash
# Run migrations
alembic upgrade head

# Verify database
psql -d aiccp -c "\dt"  # List tables
psql -d aiccp -c "\dx" # List extensions (check for vector)
```

### 3. Start Development Server
```bash
# Start FastAPI server
uvicorn app.main:app --reload --port 8000

# API docs: http://localhost:8000/docs
# Redoc: http://localhost:8000/redoc
```

### 4. Run Tests
```bash
# Run full test suite
pytest -v

# Run HTMX endpoint tests
pytest tests/test_api.py::test_dashboard -v
pytest tests/test_api.py::test_customers_page -v
pytest tests/test_api.py::test_knowledge_page -v
```

### 5. Docker Development
```bash
# Start all services
docker-compose up -d

# The API will be available at http://localhost:8000
# PostgreSQL at localhost:5432
# pgvector extension enabled automatically
```

---

## 🔒 Security & Authentication

### JWT Token Structure
```json
{
  "sub": "user-uuid",
  "tenant_id": "tenant-uuid",
  "role": "agent",
  "exp": 1234567890,
  "iat": 1234567890
}
```

### Password Hashing
- Algorithm: bcrypt
- Cost factor: 12 rounds (default)
- Salt: Auto-generated per password

### RBAC Implementation
1. Users can have multiple roles
2. Roles define permissions via `permission_roles` table
3. `check_permission()` function validates access
4. Role hierarchy determines permission precedence

---

## 📊 Data Models Summary Table

| Model | Table | Primary Key | Foreign Keys | Vector Dimensions |
|-------|-------|-------------|--------------|-------------------|
| **Tenant** | `tenants` | `id` (UUID) | - | - |
| **User** | `users` | `id` (UUID) | `tenant_id` | - |
| **Role** | `roles` | `id` (UUID) | - | - |
| **Permission** | `permissions` | `id` (UUID) | - | - |
| **Customer** | `customers` | `id` (UUID) | `tenant_id` | 1024 |
| **Document** | `documents` | `id` (UUID) | `tenant_id`, `created_by` | 1024 |
| **DocumentChunk** | `document_chunks` | `id` (UUID) | `document_id` | 1024 |
| **Conversation** | `conversations` | `id` (UUID) | `tenant_id`, `customer_id` | - |
| **Message** | `messages` | `id` (UUID) | `conversation_id`, `sender_id` | - |
| **Approval** | `approvals` | `id` (UUID) | `tenant_id`, `requester_id`, `approver_id` | - |
| **Interaction** | `interactions` | `id` (UUID) | `tenant_id`, `agent_id`, `tool_name` | - |
| **AuditEvent** | `audit_events` | `id` (UUID) | `tenant_id`, `user_id` | - |

---

## 🔧 Troubleshooting Common Issues

### Python 3.14 / Jinja2 Compatibility
**Issue:** `TypeError: cannot use 'tuple' as a dict key (unhashable type: 'dict')`  
**Solution:** Jinja2 cache disabled in `app/main.py`:
```python
jinja2_env = Environment(
    loader=FileSystemLoader("templates"),
    autoescape=select_autoescape(["html", "xml"]),
    cache_size=0,  # Disable LRU cache to avoid Python 3.14 incompatibility
)
```

### Route Shadowing with UUID Parameters
**Issue:** `/search` endpoint not matched, treated as UUID parameter  
**Solution:** Route ordering in `knowledge.py`:
```python
# /search MUST come before /{document_id}
@knowledge_router.get("/search", ...)  # Line 66
@knowledge_router.get("/{document_id}", ...)  # Line 95
```

### Bootstrap 5 Modal vs jQuery
**Issue:** `$('#modal').modal('show')` fails without jQuery  
**Solution:** Use Bootstrap 5 API:
```javascript
var bsModal = bootstrap.Modal.getInstance(modalEl);
bsModal.hide();  // or .show()
```

---

## 📦 Dependencies

### Production Dependencies
```
fastapi>=0.110.0
uvicorn>=0.27.0
sqlalchemy>=2.0.0
asyncpg>=0.29.0
psycopg[binary]>=3.1.0
pgvector>=0.2.0
pydantic>=2.0.0
pydantic-settings>=2.0.0
pyjwt>=2.10,<3.0
passlib[bcrypt]>=1.7.0
python-multipart>=0.0.7
python-dotenv>=1.0.0
alembic>=1.13.0
```

### Development Dependencies
```
pytest>=7.0.0
pytest-asyncio>=0.23.0
pytest-cov>=4.1.0
httpx>=0.25.0
```

---

## 📈 API Endpoints Status

| Endpoint | Status | Notes |
|----------|--------|-------|
| `GET /` | ✅ Complete | Dashboard |
| `GET /customers` | ✅ Complete | Customers page |
| `GET /knowledge` | ✅ Complete | Knowledge base |
| `GET /customers/new` | ✅ Complete | Modal endpoint |
| `GET /knowledge/new` | ✅ Complete | Modal endpoint |
| `GET /customers/list` | ✅ Complete | HTMX fragment |
| `GET /knowledge/search` | ✅ Complete | HTMX fragment |
| `POST /customers/create` | ✅ Complete | Form handler |
| `POST /knowledge/upload` | ✅ Complete | File upload handler |
| `GET /api/v1/health` | ✅ Complete | Health check |
| `GET /api/v1/health/database` | ✅ Complete | DB check |
| `POST /api/v1/auth/token` | ✅ Complete | JWT login |
| `GET /api/v1/auth/me` | ✅ Complete | User info |

---

## 🔄 Maintenance Commands

```bash
# Create new migration
alembic revision --autogenerate -m "description"

# Apply migrations
alembic upgrade head

# Downgrade (rollback)
alembic downgrade -1

# Show current version
alembic current

# Reset database (development only)
alembic downgrade base
alembic upgrade head
```

---

## 📞 Contact & Support

**Author:** Hatem Shalaby  
**Repository:** https://github.com/Hatemshalaby15071979/Helix-CX  
**Documentation:** [`../README.md`](../README.md) (project overview) | [`../docs/README.md`](../docs/README.md) (document index) | API Docs: http://localhost:8000/docs

---

*This document serves as the definitive reference for the Helix-CX backend repository. All agents should consult this file for understanding the project structure, data models, and workflows.*

---

## Revision 2026-11-27 — P3/P4 modules

This section corrects earlier statements and lists what now exists. It does not
replace the rest of the document; where they disagree, this section and the
source code win.

### New services

| Path | Purpose |
| --- | --- |
| `app/services/arabic.py` | Arabic normalisation, tokenisation, language detection, duplicate keys. |
| `app/services/chunking.py` | Sentence/page-aware overlapping chunker with provenance. |
| `app/services/extraction.py` | TXT/MD/CSV/JSON/PDF/DOCX validation and text extraction. |
| `app/services/ingestion.py` | Eight-state ingestion machine, versioning, idempotency, retry. |
| `app/services/model_registry.py` | Embedding model identity and change detection. |
| `app/services/retrieval.py` | Hybrid vector + PostgreSQL lexical retrieval with SQL tenant filters. |
| `app/services/citations.py` | Citation construction and database validation. |
| `app/services/chat.py` | Ollama chat client and grounded-answer prompt. |
| `app/services/answers.py` | Typed AI response pipeline. |
| `app/services/conversations.py` | Conversation lifecycle and messages. |

### Corrected claims

- **PDF and DOCX are now supported** (via `pdfminer.six` and `python-docx`), in
  addition to TXT/MD/CSV/JSON. The earlier note that only text formats were
  accepted no longer applies.
- **Uploads are no longer stored as drafts without chunks.** Every accepted
  upload runs the full ingestion pipeline; a document is only `published` after
  extraction, chunking and embedding succeed.
- **`document_chunks` now carries `tenant_id`, `document_version`,
  `normalized_text`, `similarity_key`, `content_hash`, `source_location` and
  `embedding_dimensions`.**
- **`documents` now carries `ingestion_status`, `storage_key`, `mime_type`,
  `content_hash`, `failure_stage`, `error_message`, `extracted_at`,
  `indexed_at`, `page_count`, `chunk_count` and `previous_version_id`.**
- **New table `embedding_models`** records model identity, dimensions and
  provider version.

### New API surface

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/v1/knowledge/retrieve` | Hybrid retrieval + citations + evidence decision. |
| POST | `/api/v1/knowledge/{id}/reprocess` | Re-chunk and re-embed from stored text. |
| POST/GET | `/api/v1/conversations` | Create / list conversations. |
| GET/PATCH | `/api/v1/conversations/{id}` | Read / update a conversation. |
| GET/POST | `/api/v1/conversations/{id}/messages` | History / human message. |
| POST | `/api/v1/conversations/{id}/answer` | Run the AI answer pipeline. |
| POST | `/api/v1/conversations/{id}/close`, `/reopen`, `/transfer`, `/escalate` | Lifecycle. |

### Evaluation

- Dataset: `scripts/eval/rag_dataset.py` (124 deterministic examples).
- Harness: `scripts/eval/run_rag_eval.py`; results in
  `scripts/eval/results/rag_eval.{json,md}`.
- Current status and measured defects: `IMPLEMENTATION_STATUS.md`.
### Revision 2026-11-27 — F-034 answerability gate

| Path | Purpose |
| --- | --- |
| `app/services/answerability.py` | Independent evidence gate: coverage + vector agreement, source validity, contradiction detection, query scope. Returns a typed outcome and the signals behind it. |
| `tests/test_answerability.py` | 17 acceptance tests, including three pipeline tests proving the model cannot override a refusal. |
| `scripts/eval/safety_dataset.py` | 174 labelled safety cases (108 answerable, 66 must-not-answer) with a deterministic validation/holdout split. |
| `scripts/eval/calibrate_answerability.py` | Grid search on validation, single report on holdout, per-case signal dump. |
| `scripts/eval/analyze_answerability.py` | Measurement harness for the original F-034 report. |
| `scripts/eval/results/ANSWERABILITY_ANALYSIS.md` | Distributions, root causes, calibration result and false-escalation breakdown. |
| `scripts/eval/results/rag_eval_after_lexical_fix.json` | RAG metrics after the lexical-arm fix; the original `rag_eval.json` is preserved. |

### Revision 2026-11-27 — F-036 temporal validity

| Path | Purpose |
| --- | --- |
| `app/services/temporal.py` | One pure classifier for draft/scheduled/current/expired/superseded/archived/unknown, plus UTC normalisation. |
| `alembic/versions/dbc187cb14cf_p4_temporal_validity_and_supersession.py` | `effective_from`, `effective_to`, `superseded_by_id`, index, and backfill for existing published documents. |
| `app/services/retrieval.py` | Current-policy and historical (`as_of`) filters applied in SQL before ranking. |
| `app/services/ingestion.py` | Publishing sets `effective_from`; supersession closes the previous version at the same instant. |
| `tests/test_temporal.py` | 11 acceptance tests for supersession, effective windows, conflicts and mid-conversation version changes. |
| `scripts/eval/results/rag_eval_after_temporal.json` | Metrics confirming the temporal filter did not change retrieval quality. |

### Revision 2026-11-27 — P4 B3 tool registry

| Path | Purpose |
| --- | --- |
| `app/services/tool_registry.py` | Eight typed tool contracts and the deterministic dispatcher (allowlist, enabled gate, permission, argument validation, audit). |
| `app/services/tool_handlers.py` | Read handlers for knowledge search, customer, history and cases, plus the input/output schemas for all eight tools. |
| `app/models/support_case.py` | `support_cases` table behind the case tools. |
| `alembic/versions/7c596bf3621a_p4_b3_support_cases.py` | Creates `support_cases` with named foreign keys. |
| `app/api/tools.py` | Serves the registry and `POST /tools/{name}/execute`; the old static definition dict is gone. |
| `tests/test_tool_registry.py` | 16 tests for allowlist, permissions, argument typing, tenant isolation, audit and typed failures. |

### Revision 2026-11-27 — P4 B4 approval-bound execution

| Path | Purpose |
| --- | --- |
| `app/services/approvals.py` | Fingerprint binding, request de-duplication, ordered execution guards, before/after state and the audit trail. |
| `alembic/versions/e612000dd64e_p4_b4_approval_bound_execution.py` | Adds the binding, expiry and execution columns and the named interaction foreign key. |
| `app/api/approvals.py` | `POST /approvals/action` raises a bound request; `POST /approvals/{id}/execute` runs it once. Decision refuses expired rows. |
| `tests/test_approvals.py` | 23 tests: payload substitution, tampering, expiry, replay, cross-tenant, self-approval, approver/requester permission changes, before/after. |

### Revision 2026-11-27 — P4 B5 authenticated HTMX surface

| Path | Purpose |
| --- | --- |
| `app/web.py` | All HTML routes: cookie session, CSRF dependency, tenant-scoped pages and fragments. |
| `app/services/authentication.py` | One credential-verification path shared by the token endpoint and the browser sign-in. |
| `app/services/customers.py` | Customer creation and the duplicate-name rule shared by the API and the form. |
| `templates/login.html`, `templates/tools.html`, `templates/fragments/customer-detail.html`, `templates/fragments/form-error.html` | New pages and fragments. |
| `tests/test_web.py` | 18 tests: session, CSRF, tenant scoping, escaping, search, upload, tools page. |

### Revision 2026-11-27 — P4 B6 journey and F-035 bilingual retrieval

| Path | Purpose |
| --- | --- |
| `app/services/bilingual.py` | English-to-Arabic domain lexicon and query translation. |
| `tests/test_journey.py` | The 19-step acceptance journey against PostgreSQL. |
| `tests/test_bilingual.py` | 8 tests for translation and cross-lingual coverage. |
| `scripts/eval/results/rag_eval_f035_baseline.json`, `rag_eval_f035_final.json` | Before/after RAG metrics for F-035. |
| `scripts/eval/results/answerability_calibration_f035_final.json` | Re-calibration on the 174 labelled cases after F-035. |

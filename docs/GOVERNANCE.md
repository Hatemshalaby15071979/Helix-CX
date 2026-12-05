# AICCP Governance

## Product Identity

- **Product:** Helix-CX — Arabic Enterprise Contact Centre AI Platform
- **Version:** v0.1.0-rc2 (engineering acceptance; production deployment is NO-GO)
- **Repository:** Hatemshalaby15071979/Helix-CX
- **License:** MIT

See the root [`README.md`](../README.md) for the product overview and current
status, and [`PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](PHASE_13_FINAL_RELEASE_GOVERNANCE.md)
for the external gates that block deployment. The active plan is
[`../PLAN.md`](../PLAN.md).

## Scope

This project implements an enterprise-grade AI platform for Arabic contact centres, providing:

1. AI-assisted agent support with Arabic/English understanding
2. RAG-based procedure retrieval with citations
3. CRM integration with controlled tools
4. Human approval workflow for consequential actions
5. Tenant isolation and audit trails
6. Supervisor dashboards with real metrics

## Inherited Invariants (from ../CONSTITUTION.md)

All 19 rules apply, including:
- Identity precedes implementation
- Truth is paramount
- Evidence over assertion
- Fail closed
- Simulated/historical/live data distinct
- Arabic content preservation
- Provider interface replacement

## Technical Architecture

### Backend Stack
- Python 3.11+ (development venv 3.14; container base 3.11)
- FastAPI (async web framework)
- Pydantic 2 (data validation)
- SQLAlchemy 2.0 (ORM)
- Alembic (migrations)
- PostgreSQL 16 with pgvector
- Redis (throttling and distributed state)
- LangGraph (agent orchestration and durable checkpoints)
- Ollama-compatible endpoint (local LLM/embedding provider by default)

### Frontend Stack
- Jinja2 server-rendered templates
- HTMX for partial updates
- Hand-written CSS with RTL/LTR support
- No separate JavaScript build step or SPA framework

### AI Architecture
- Provider-independent adapter pattern
- Ollama-compatible endpoint by default
- Optional OpenAI-compatible endpoint
- Multilingual embeddings stored in pgvector (`EMBEDDING_DIMENSIONS` must match the schema)
- LangGraph supervisor with bounded knowledge, CRM, support and escalation specialists
- Citation, answerability and output guards around model output

### DevOps Stack
- Docker (containerization)
- Docker Compose (development and non-production smoke)
- GitHub Actions (CI)
- OpenTelemetry (tracing)
- Prometheus + Grafana (metrics and dashboard definitions)

## Security Model

### Authentication
- JWT access tokens with secure cookies
- Password hashing with bcrypt
- Redis-backed login throttling and account lockout
- MFA is **not implemented** and is not claimed

### Authorization
- Role-Based Access Control (RBAC)
- 8 predefined roles with granular permissions
- Tenant-scoped data access
- PostgreSQL Row-Level Security on tenant tables, verified by an HMAC-signed tenant context
  and a runtime role that is `NOSUPERUSER` / `NOBYPASSRLS`

### AI Safety
- No unlimited tool use from LLM
- All tool calls validated by application logic
- Citation validation against actual document chunks
- Escalation for unsupported/conflicting queries
- Human approval for CRM modifications

### Data Governance
- All documents indexed with tenant context
- No cross-tenant data leakage
- Audit log for all critical operations
- Retention policies configurable per tenant

## Database Schema Overview

```
tenants/
  id (UUID, PK)
  name, domain, settings
  created_at

organizations/
  id (UUID, PK)
  tenant_id (FK)
  name, settings

users/
  id (UUID, PK)
  tenant_id, organization_id (FK)
  email, password_hash, status
  created_at, last_login

roles/
  id (UUID, PK)
  tenant_id, name, description
  permissions (JSONB)

user_roles/
  user_id (FK), role_id (FK)
  assigned_at

customers/
  id (UUID, PK)
  tenant_id, crm_id
  name, email, phone, status
  metadata (JSONB)

conversations/
  id (UUID, PK)
  tenant_id, customer_id, session_id
  started_at, ended_at, summary

messages/
  id (UUID, PK)
  conversation_id (FK)
  role (user/assistant/system)
  content, metadata
  created_at

documents/
  id (UUID, PK)
  tenant_id, version
  title, type, language, status
  content_path, metadata (JSONB)
  created_at, updated_at

document_chunks/
  id (UUID, PK)
  document_id (FK)
  content, chunk_index
  embedding (vector)

approvals/
  id (UUID, PK)
  tenant_id, user_id (FK requesting)
  approver_id (FK), target_type
  target_id, action, data
  status (pending/approved/rejected)
  created_at, decided_at

audit_events/
  id (UUID, PK)
  tenant_id, user_id
  type, description
  metadata (JSONB)
  ip_address, created_at
```

## API Design

### Authentication Endpoints
- `POST /api/v1/auth/login` - Issue JWT
- `POST /api/v1/auth/logout` - Invalidate session
- `POST /api/v1/auth/refresh` - Refresh token
- `POST /api/v1/auth/reset-password` - Request reset
- `POST /api/v1/auth/reset-password/confirm` - Confirm reset

### Customer Endpoints
- `GET /api/v1/customers` - Search customers
- `GET /api/v1/customers/{id}` - Get customer details
- `GET /api/v1/customers/{id}/history` - Interaction history

### Knowledge Endpoints
- `POST /api/v1/documents` - Upload document
- `GET /api/v1/documents` - List documents
- `GET /api/v1/documents/{id}` - Get document
- `DELETE /api/v1/documents/{id}` - Delete document
- `POST /api/v1/knowledge/search` - Search knowledge base

### Conversation Endpoints
- `POST /api/v1/conversations` - Start conversation
- `POST /api/v1/conversations/{id}/messages` - Add message
- `GET /api/v1/conversations/{id}` - Get conversation

### Tool Endpoints
- `POST /api/v1/tools/search_knowledge` - RAG retrieval
- `GET /api/v1/tools/get_customer` - CRM lookup
- `POST /api/v1/tools/create_case` - Create support case

### Approval Endpoints
- `GET /api/v1/approvals` - List pending approvals
- `POST /api/v1/approvals/{id}/approve` - Approve action
- `POST /api/v1/approvals/{id}/reject` - Reject action

## Roles and Permissions

| Role | Description | Key Permissions |
|------|-------------|-----------------|
| superadmin | Platform-wide admin | All tenants, system config |
| admin | Org admin | Org users, settings, tenant data |
| manager | Contact centre manager | All agents, reports |
| supervisor | Team leader | Approve cases, view team data |
| agent | Contact centre agent | Customer search, cases (limited) |
| kbase | Knowledge manager | Document upload, search |
| auditor | Read-only analyst | Audit logs, reports |
| viewer | Read-only user | Limited dashboard view |

## Deployment Configuration

### Environment Variables
```
# Database
DATABASE_URL=postgresql+psycopg://user:pass@db:5432/aiccp
POSTGRES_DB=aiccp
POSTGRES_USER=aiccp
POSTGRES_PASSWORD=<secret>

# Redis
REDIS_URL=redis://redis:6379/0

# Auth
SECRET_KEY=<32-char-secret>
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30

# Ollama
OLLAMA_BASE_URL=http://ollama:11434
EMBEDDING_MODEL=llama3.2:latest
CHAT_MODEL=llama3.2:latest

# Tenant
DEFAULT_TENANT_ID=<uuid>
```

### Docker Compose Services
- `db` - PostgreSQL 15
- `redis` - Redis 7
- `web` - FastAPI backend
- `worker` - Celery worker
- `ollama` - Ollama LLM server (optional)
- `rafana` - Grafana (optional)

## CI/CD Pipeline

### GitHub Actions Workflows
1. `ci/backend.yml` - Backend tests, lint, type check
2. `ci/frontend.yml` - Frontend tests, lint, build
3. `ci/integration.yml` - Integration tests
4. `ci/e2e.yml` - End-to-end tests (Playwright)
5. `ci/security.yml` - Secret scan, dependency audit
6. `ci/docker.yml` - Build and push images
7. `ci/helm.yml` - Validate Helm chart
8. `release.yml` - Create GitHub Release

### Quality Gates
- All tests must pass (frontend, backend, integration, e2e)
- Code coverage >= 85% for core modules
- No critical security vulnerabilities
- Helm lint passes
- Docker images build successfully

## Monitoring and Observability

### Metrics
- API request count and latency
- Database query performance
- RAG retrieval time and accuracy
- Model inference time and token usage
- Approval wait times
- Tenant isolation violations (security)

### Traces
- End-to-end request tracing
- Tool invocation tracing
- Approval workflow tracing

### Logs
- Structured JSON logs
- Request correlation IDs
- Tenant context in all logs
- No PII in logs

## Known Limitations

1. **Arabic evaluation**: Benchmark is synthetic; real-world performance may vary by dialect
2. **Document formats**: PDF processing has limitations; scanned PDFs require OCR
3. **Voice**: Simulated only until real Twilio/Asterisk credentials available
4. **CRM**: Local implementation; external integrations require credentials
5. **Multi-tenancy**: Tested but not exhaustively verified against all edge cases

## Decision Log

Decisions made during implementation:

| # | Decision | Rationale | Date |
|---|----------|-----------|------|
| 1 | Use HTMX for admin interfaces | No build tooling, simpler operations | 2026-11-27 |
| 2 | pgvector over external vector DB | Simpler ops, single database | 2026-11-27 |
| 3 | Local CRM first | Demonstrates pattern, works offline | 2026-11-27 |
| 4 | Ollama default provider | On-premises, data privacy | 2026-11-27 |
| 5 | Arabic embeddings critical | Core requirement for Arabic search | 2026-11-27 |
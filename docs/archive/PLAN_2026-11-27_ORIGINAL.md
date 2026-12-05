> **ARCHIVED 2026-12-05 (R11-A).** This is the original Phase 0–9 implementation
> plan, preserved for traceability. It is **not** the active plan. The active,
> executable plan is [`../../PLAN.md`](../../PLAN.md). Do not follow this file.

# Arabic Enterprise Contactcenter AI Platform - Implementation Plan

## Executive Summary

This plan outlines the full build, test, deploy, document, pack, and release process for an AI assistant for Arabic contact-centre agents. The system will understand Arabic/English (Egyptian and Gulf dialects), search company procedures via RAG, integrate with CRM, and provide traceable audit records.

---

## Phase 0: Foundation & Governance Setup

### Step 0.1: Create Repository Root Structure
**File:** `agents.md` (repo root)

The `agents.md` is the single source of truth for the entire project's build ledger. It follows the pattern from `Helix-Codex/agents.md` and `live-support-assistant/AGENTS.md`. Each completed step is recorded here with:
- Step identifier
- Description
- Commit hash
- Test results
- Key decisions

### Step 0.2: Create Constitution
**File:** `00_CONSTITUTION.md` (repo root)

The workspace constitution establishes core principles:
- **Identity precedes implementation** - every surface, agent, and interface has defined role/boundaries
- **Truth is paramount** - tests must pass, claims must be reproducible
- **Evidence over assertion** - every gate needs can-fail proof
- **Fail closed** - absent bundles, unverified signatures are refusals
- **Simulated/historical/live data distinct** - sample never labeled live

### Step 0.3: Create Governance
**File:** `governance.md` (repo root)

App-specific operating rules including:
- Scope and boundaries
- Inherited invariants from constitution
- Technical stack decisions
- Security and data isolation rules

---

## Phase 1: Backend Infrastructure

### Step 1.1: Python Project Scaffold
- Create `backend/` directory
- Set up `pyproject.toml` with dependencies:
  - FastAPI (web framework)
  - LangGraph (AI orchestration)
  - pgvector (vector database)
  - psycopg2/psycopg (PostgreSQL adapter)
  - Pydantic (data validation)
  - LangChain for RAG
- Configure `.gitignore`
- Add initial test suite skeleton

**Tests:** Initial import and environment tests

### Step 1.2: Database Schema & migrations
- PostgreSQL schema with pgvector extension
- Tables: users, agents, sessions, crm_contacts, procedures_documents, knowledge_base_chunks, interactions, audit_logs
- Alembic migrations
- Vector embedding storage for RAG

**Tests:** Schema validation, migration verification

### Step 1.3: Authentication & Authorization Layer
- Session management with secure cookies
- JWT-based authentication
- Role-based access control (superadmin, admin, agent, agent-lead)
- Rate limiting and brute-force protection

**Tests:** auth boundary tests, isolation tests

---

## Phase 2: RAG System (Procedure Search)

### Step 2.1: Document Ingestion Pipeline
- PDF/JSON/CSV parsing for company procedures
- Arabic text processing (right-to-left, dialect handling)
- Text chunking with LangChain
- Embedding generation (Ollama model for Arabic)
- Vector storage in pgvector

**Tests:** ingestion tests, embedding quality tests

### Step 2.2: Retrieval Service
- Semantic search endpoint
- Hybrid retrieval (vector + keyword)
- Result ranking and filtering
- Confidence scoring

**Tests:** retrieval accuracy, Arabic dialect coverage

### Step 2.3: Evaluation Dataset
- Create synthetic test dataset in Arabic/English
- Egyptian and Gulf dialect samples
- Evaluation metrics (retrieval recall, relevance)

**Tests:** evaluation pipeline

---

## Phase 3: CRM Integration

### Step 3.1: CRM Connector Layer
- Salesforce sandbox integration (or simulated CRM)
- Customer data models
- CRUD operations with proper scoping

**Tests:** CRM isolation, data privacy tests

### Step 3.2: CRM Tool Tools for Agents
- Customer lookup
- Interaction history
- Approved update operations (notes, status)

**Tests:** Tool usage safety, escalation tests

---

## Phase 4: AI Agent System

### Step 4.1: LangGraph Agent Definition
- Multi-agent architecture (main agent, tool agents, escalation agent)
- Arabic/English language handling
- Dialect detection and normalization
- Safe tool calling with approval prompts

**Tests:** Agent behavior tests, safety tests

### Step 4.2: Tool Integration
- RAG retriever tool
- CRM lookup tool
- CRM update tool (with safeguards)
- Escalation tool

**Tests:** Tool orchestration, safe delegation

### Step 4.3: Escalation System
- Confidence-based escalation to human
- Sensitive topic detection
- Conversation handoff mechanism

**Tests:** Escalation decision tests

---

## Phase 5: Voice/Contact Center Integration

### Step 5.1: Voice Interface
- Twilio Media Streams or Asterisk integration
- Speech-to-text (Arabic support)
- Text-to-speech (Arabic synthesis)
- Real-time transcription display

**Tests:** Voice pipeline tests

### Step 5.2: Contact Center Workflow
- Call state management
- Agent session binding
- Interaction logging
- After-call work automation

**Tests:** Call flow tests, state management

---

## Phase 6: Frontend (TypeScript)

### Step 6.1: Admin Dashboard
- FastAPI + HTMX (following Helix-Codex pattern)
- No JavaScript build tooling (per operational policy)
- HTMX for dynamic interactions
- Alpine.js for lightweight state

**Features:**
- Agent performance dashboard
- Knowledge base management
- RAG evaluation results
- System health monitoring

**Tests:** Admin UI tests

### Step 6.2: Agent Interface
- Call control panel
- Real-time transcription
- Knowledge base search
- Customer context display

**Tests:** Agent workflow tests

---

## Phase 7: Testing & Evaluation

### Step 7.1: Automated Test Suite
- Unit tests for all components
- Integration tests for workflows
- Security tests (RBAC, isolation)
- Performance benchmarks

### Step 7.2: Arabic/English Evaluation Report
- Dialect coverage tests
- Retrieval accuracy metrics
- Response quality assessment
- Safety evaluation

### Step 7.3: End-to-End Tests
- Complete call flow simulation
- RAG query → response cycle
- CRM integration verification

---

## Phase 8: Documentation & Artifacts

### Step 8.1: Architecture Diagram
- System component diagram
- Data flow diagrams
- API specification

### Step 8.2: API Documentation
- OpenAPI/Swagger spec
- Usage examples

### Step 8.3: Operational Runbook
- Deployment procedures
- Monitoring setup (OpenTelemetry + Grafana)
- Rollback and recovery procedures
- Incident response playbook

### Step 8.4: Installation Guide
- Environment setup
- Docker deployment
- Kubernetes manifests

---

## Phase 9: Release Packaging

### Step 9.1: Container Images
- Backend API container
- Frontend static assets
- CI/CD pipeline (GitHub Actions)

### Step 9.2: Release Artifacts
- Docker images with tags
- Helm charts (optional)
- Release notes

### Step 9.3: Documentation Bundle
- README with quick start
- LICENSE file
- Contribution guidelines
- Security disclosure policy

---

## Key Technical Decisions (to be confirmed)

| Decision | Option A | Option B | Recommendation |
|----------|----------|----------|----------------|
| LLM Backend | Ollama (local) | OpenAI API | Ollama for data privacy |
| Vector Store | pgvector | Weaviate | pgvector (simpler ops) |
| Frontend | HTMX/Alpine | React/Vue | HTMX (no build) |
| Voice | Twilio Media Streams | Asterisk | Twilio (easier demo) |
| CRM | Salesforce sandbox | Mock CRM | Salesforce (realistic demo) |

---

## Success Criteria

1. **Functional**: Agent handles 80%+ of sample queries without escalation
2. **Arabic Support**: 90%+ accuracy on Egyptian/Gulf dialect queries
3. **Safety**: Zero unauthorized CRM modifications
4. **Performance**: Response time <2s for RAG queries
5. **Test Coverage**: 80%+ code coverage
6. **Documentation**: All deliverables published

---

## Open Questions

1. Do we need real Salesforce sandbox or will mock CRM suffice for demo?
2. Which specific Arabic model for embeddings (e.g., all-MiniLM-L6-v2-ar)?
3. Twilio vs Asterisk for voice - any existing infrastructure?
4. Target deployment environment (cloud, on-prem, hybrid)?
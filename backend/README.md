# 🚀 Helix-CX - Arabic Enterprise Contact Centre AI Platform

**Intelligent Contact Centre AI Platform built for Arabic language enterprises**

[![CI](https://github.com/Hatemshalaby15071979/Helix-CX/actions/workflows/ci.yml/badge.svg)](https://github.com/Hatemshalaby15071979/Helix-CX/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-green)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15%2B-blue)](https://www.postgresql.org/)
[![License](https://img.shields.io/badge/License-MIT-yellow)](LICENSE)

---

## 🎯 Overview

Helix-CX is a modern contact centre AI platform designed for Arabic language enterprises. It provides:

- **Multi-tenant SaaS architecture** with RBAC (Role-Based Access Control)
- **RAG-powered knowledge base** with Arabic NLP support
- **LangGraph orchestration** for AI agent workflows
- **Real-time conversation analytics** with sentiment analysis
- **HTMX-powered admin frontend** (no JavaScript build system)

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    Helix-CX Architecture                     │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  ┌─────────────┐    ┌─────────────┐    ┌─────────────┐      │
│  │   HTMX      │    │   FastAPI   │    │   Admin     │      │
│  │   Frontend  │◄──►│   Backend   │◄──►│   Panel     │      │
│  └─────────────┘    └─────────────┘    └─────────────┘      │
│                           │                                    │
│                           ▼                                    │
│  ┌─────────────┐    ┌─────────────┐    ┌─────────────┐      │
│  │  PostgreSQL │◄──►│   Ollama    │◄──►│  LangGraph  │      │
│  │  + pgvector │    │    LLM      │    │  Orchestration│    │
│  │             │    │  (Local)    │    │             │      │
│  └─────────────┘    └─────────────┘    └─────────────┘      │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

---

## 🛠️ Tech Stack

| Layer | Technology |
|-------|------------|
| **Backend** | FastAPI (async), SQLAlchemy 2.0, Pydantic V2 |
| **Database** | PostgreSQL 15+ with pgvector extension |
| **AI/LLM** | Ollama (local LLM), LangGraph orchestration |
| **Auth** | OAuth2 + JWT, bcrypt password hashing |
| **Deployment** | Docker, Multi-stage builds |

---

## 🚀 Quick Start

### Prerequisites

- Python 3.11+
- PostgreSQL 15+ with pgvector extension
- Docker & Docker Compose

### Installation

```bash
# Clone the repository
git clone https://github.com/Hatemshalaby15071979/Helix-CX.git
cd Helix-CX/backend

# Create virtual environment
python -m venv .venv
source .venv/bin/activate  # Linux/Mac
# .venv\Scripts\activate  # Windows

# Install dependencies
pip install -e .[dev]

# Configure environment
cp .env.example .env
# Edit .env with your configuration

# Run migrations
alembic upgrade head

# Start development server
uvicorn app.main:app --reload
```

### Docker Setup

```bash
# Start all services
docker-compose up -d

# The API will be available at http://localhost:8000
# API docs: http://localhost:8000/docs
```

---

## 📡 API Endpoints

### Health Check
- `GET /api/v1/health` - Basic health check
- `GET /api/v1/health/database` - Database connectivity check

### Authentication
- `POST /api/v1/auth/token` - Login (OAuth2 password flow)
- `POST /api/v1/auth/token/refresh` - Refresh access token
- `GET /api/v1/auth/me` - Get current user info

### Customer Management
- `GET /api/v1/customers` - List customers (paginated)
- `POST /api/v1/customers` - Create customer

### Knowledge Base
- `GET /api/v1/knowledge` - List documents
- `POST /api/v1/knowledge` - Upload document (RAG-enabled)

### Tools
- `GET /api/v1/tools` - List tools
- `POST /api/v1/tools/{tool_id}/execute` - Execute tool

### Approvals
- `GET /api/v1/approvals` - List approvals
- `POST /api/v1/approvals` - Request approval

---

## 🧪 Testing

```bash
# Run all tests
pytest -v

# Run with coverage
pytest --cov=app --cov-report=html

# Run specific test file
pytest tests/test_api.py -v
```

---

## 🏷️ RBAC Roles

| Role | Description |
|------|-------------|
| `superadmin` | System-wide administration (100) |
| `admin` | Tenant administration (90) |
| `manager` | Department management (80) |
| `supervisor` | Team supervision (70) |
| `auditor` | Compliance and auditing (40) |
| `kbase` | Knowledge base management (60) |
| `agent` | Customer interaction (50) |
| `viewer` | Read-only access (10) |

---

## 📊 Development Phases

| Phase | Status | Description |
|-------|--------|-------------|
| **Phase 1** | ✅ Complete | Backend infrastructure, models, API |
| **Phase 2** | 🔄 In Progress | RAG system, document ingestion |
| **Phase 3** | ⏳ Pending | CRM integration, adapters |
| **Phase 4** | ⏳ Pending | AI Agents (LangGraph orchestration) |
| **Phase 5** | ⏳ Pending | Voice Integration |
| **Phase 6** | ⏳ Pending | HTMX Frontend |
| **Phase 7** | ⏳ Pending | Test suite expansion |
| **Phase 8** | ⏳ Pending | Documentation |
| **Phase 9** | ⏳ Pending | Production deployment scripts |

---

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

Please read [Contributing Guidelines](CONTRIBUTING.md) for details.

---

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

---

## 📞 Contact

**Hatem Shalaby** - [hatem@example.com](mailto:hatem@example.com)

Project Link: [https://github.com/Hatemshalaby15071979/Helix-CX](https://github.com/Hatemshalaby15071979/Helix-CX)

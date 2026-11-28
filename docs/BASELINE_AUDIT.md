# AICCP / Helix-CX — Baseline Audit (Phase 0)

Date: 2026-11-27
Inspector: AICCP Agent (autonomous mandate execution)
Repo: `Helix-CX` (local workspace: `Arabic Enterprise Contactcenter AI platform`)
Git commit at baseline: `e6c4572` (single commit: "docs: add foundation files")
Git status: `agents.md` modified, `backend/` untracked (never committed)
Remotes: none configured at audit time. Tags: none.

## 1. Governance state

| Artifact | State | Finding |
|---|---|---|
| `00_CONSTITUTION.md` | Present (3.9 KB) | 19 core rules, verified readable, no contradictions detected with governance.md |
| `governance.md` | Present (8.4 KB) | Full technical spec: stack, tenancy, RBAC, RAG, approvals, deployment |
| `agents.md` | Present, modified | Build ledger; last entry predates any backend code |
| `plan.md` | Present (8.0 KB) | Roadmap consistent with constitution |
| Licensing | No LICENSE file | License model not pinned — **limitation, must resolve before release (Phase 14)** |
| SECURITY.md / THREAT_MODEL | Absent | Required by Phase 9 |

## 2. Backend source state (verified by file inspection)

### 2.1 What exists

- `pyproject.toml` — Poetry project, Python ≥3.12; fastapi 0.115, sqlalchemy[asyncio] 2.0.30, asyncpg + psycopg (dual drivers), alembic, pgvector 0.2, python-jose, passlib[bcrypt], langchain/langgraph 0.3, celery, PyPDF2, python-docx.
- `requirements.txt` — **conflicting** second dependency definition (fastapi >=0.109, langgraph >=0.1, extra arabic-reshaped/python-bidi/ollama). Governance requires a single authoritative definition; `requirements.txt` must be regenerated from `pyproject.toml` (mandate rule).
- Models (10 files): `tenant`, `user`, `role`, `customer`, `document`, `conversation`, `message`, `audit_event`, `approval`, `interaction` — all define UUID PKs, tenant FKs, pgvector `Vector(1024)` on customer/document/chunk.
- `migrations/versions/20240101_000000_initial.py` — **complete initial migration exists** creating pgvector extension + 11 tables + indexes. (Earlier session notes claimed `versions/` was empty; verified false on re-inspection.)
- API layer: 7 router files (`auth`, `customers`, `knowledge`, `approvals`, `tools`, `health`, `__init__`) — almost all handlers are `TODO` stubs; no aggregator router; no schemas package.
- `core/auth.py` — JWT + passlib/bcrypt helpers, but imports `app.core.config` which **does not exist**.
- `core/celery_app.py` — Celery app wired to missing `app.core.config`.
- `db/__init__.py` — async engine/session factory; imports missing `app.core.config`; uses deprecated `declarative_base()`; `get_session` is an unmarked generator used as if it were a FastAPI dependency.
- `Dockerfile` (python:3.11, Poetry 1.8.2, requires `poetry.lock` — **no poetry.lock exists**), `docker-compose.yml` (postgres+pgvector, redis, ollama, backend, worker, beat, prometheus, grafana) — structurally plausible but references `app.main:app` which **does not exist**.
- `.env.example`, `prometheus/prometheus.yml` present.
- `tests/` empty. No `.github/` (no CI). No `LICENSE`. No frontend templates.

### 2.2 Hard defects found (blocker level)

1. **`app/core/config.py` missing** — imported by `db/__init__.py`, `core/auth.py`, `core/celery_app.py`, `api/auth.py`. The application package **cannot be imported at all** in its current state. Verified by inspection (file does not exist in `app/core/`).
2. **`app/main.py` missing** — Dockerfile HEALTHCHECK, CMD, and docker-compose all target `app.main:app`.
3. **`app/models/__init__.py` broken imports** — imports `UserRoleAssociation` from `user.py`, but the class is defined in `role.py` → `ImportError` on `import app.models`. Also fails to export `Conversation`, `Message`, `AuditEvent`, `Approval`, `Interaction` (which `migrations/alembic/env.py` imports from `app.models` → `ImportError` in Alembic).
4. **Three competing user-role association mechanisms**: `user_roles_table` (user.py), `UserRole` mapped on the same table `user_roles` (user.py), `UserRoleAssociation` on table `user_role_associations` (role.py), plus unused `role_users_table` (role.py). Additionally `role.py`'s `Role.users` relationship references `user_roles_table`, which is **not defined in role.py's namespace** → `NameError` at class-body evaluation. The model layer is unimportable even if `config.py` existed.
5. **Alembic `env.py` online runner is broken** — constructs `AsyncEngine(pool.class_=pool.NullPool, creator=...)` with no URL and an identity creator; `alembic upgrade head` would raise at import/run time.
6. **Driver mismatch** — `alembic.ini` uses `postgresql+asyncpg://` while `db/__init__.py` and `.env.example` use `postgresql+psycopg`. One authoritative driver must be chosen.
7. **Naive datetimes** — `datetime.utcnow` defaults across user/role models (deprecation-adjacent, non-tz-aware); mixed with `func.now()` in tenant.py.
8. **Approval model lacks mandate-required fields** (Phase 12): expiration, payload fingerprint, before/after state, execution evidence.
9. **Document model lacks versioning/effective-date fields** (mandate Phase 10: document versions + effective dates); `DocumentChunk` has no `tenant_id` (blocks direct tenant-scoped chunk queries).
10. **No RBAC seeding** — initial migration creates `roles` but inserts no system roles; permission checks have no data to check against.
11. **No refresh-token store** — Phase 2 requires refresh rotation with replay protection; no table, no model, no logic.
12. **passlib 1.7.4** is unmaintained and broken on recent Python; mandate prefers **Argon2id** — must switch to `argon2-cffi`.
13. `Vector(1024)` pinned in three places before the embedding-model benchmark mandated in decision #2 (BGE-M3 is 1024-dim, so dimensions are currently consistent but the decision must be recorded).

### 2.3 Environment capabilities (verified)

- Python 3.14.4 available; `pip3` available; network access to PyPI verified (HTTP 200).
- Docker CLI present; daemon availability **not yet verified** (needed for PostgreSQL+pgvector integration tests and deployment validation).
- Poetry **not installed**; `psql` **not installed** → local verification must use pip venv + Docker; `poetry.lock` cannot be generated locally, so Dockerfile must move to `requirements.txt`-based install (recorded as ADR).
- Node 24 + npm available (for Playwright e2e later).

## 3. Phase verdict and plan mapping

Actual source state is documented above; the implementation plan now corresponds to real files:

| Phase | Action against real state |
|---|---|
| 1 | Create `app/core/config.py`, `app/main.py`; fix `db/__init__.py` (DeclarativeBase, tz-aware); consolidate user-role association to a single `UserRole` mapping (drop `UserRoleAssociation`, `role_users_table`, bare `user_roles_table`); fix `models/__init__.py` exports; add `RefreshToken` model; add document versioning + chunk `tenant_id`; add approval evidence fields; seed 8 system roles; rewrite initial migration to match models; fix `env.py`; standardize on `postgresql+psycopg`; regenerate `requirements.txt` from `pyproject.toml`. |
| 2 | Argon2id (`argon2-cffi`), JWT access + rotating refresh tokens with replay detection, tenant context from verified identity only. |
| 3 | Replace CRM/CC stubs with real repository + service CRUD (no hardcoded data). |
| 4–6 | Arabic normalization, ingestion pipeline, RAG with Ollama embeddings + pgvector hybrid retrieval, citation validation, controlled single-workflow assistant with tool registry and approval engine. |
| 7 | Jinja2 + HTMX workspace, vendor assets locally, 15 screens, RTL/LTR. |
| 8 | Provider-independent voice/CRM adapters, simulated adapter default. |
| 9 | Threat model, rate limiting, CSRF, audit hardening, SECURITY.md |
| 10 | Unit + PostgreSQL integration (Docker) + Playwright e2e; 100+ RAG eval examples. |
| 11–12 | Dockerfile fixes (no poetry), docker-compose validation, CI with pinned-action SHAs, SBOM. |
| 13 | 25+ docs including SHIPMENT_READINESS, ARCHITECTURE_DECISIONS, BUILD_LEDGER. |
| 14 | Commit history preserved; GitHub publication **awaiting credentials** — marked, not fabricated. |

Known constraints honored: no SQLite substitute for PostgreSQL integration testing; no deployment claims without evidence; missing `LICENSE` is a documented limitation, not silently chosen.

**Phase 0 exit criterion met: actual source state is documented and the plan maps to real files.**

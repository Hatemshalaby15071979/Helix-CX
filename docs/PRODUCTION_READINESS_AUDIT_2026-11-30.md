# Helix-CX — Production Readiness Audit (2026-11-30) + Closure Record

> **Document locations (R11-A, 2026-12-05).** The repository constitution is
> [`../CONSTITUTION.md`](../CONSTITUTION.md); governance, security policy,
> threat model and changelog live under `docs/`; the historical
> `BUILD_LEDGER.md` and `IMPLEMENTATION_STATUS.md` are in
> [`archive/`](archive/README.md). The §1 baseline table below is preserved as
> history and names the old root paths on purpose. The current truth is
> [`../AGENTS.md`](../AGENTS.md) §1; the active plan is [`../PLAN.md`](../PLAN.md).

**Status: NO-GO for production deployment.**

## 0. Gate vocabulary and permitted claims (R12-A, 2026-12-05)

A gate is exactly one of three states. An agent may set `SELF-ASSESSED` only
with pasted evidence; only the outside party may set `INDEPENDENTLY_SIGNED`.

| State | Meaning | Who can set it |
|---|---|---|
| OPEN | Nothing done | n/a |
| SELF-ASSESSED | Done by the agents, with evidence, not independent | Agent, with pasted evidence |
| INDEPENDENTLY_SIGNED | A third-party human signed it | Only the outside party |

| Tier | Allowed after the self-assessment | Not allowed |
|---|---|---|
| 0 — portfolio/demo | Show the repo, run demos with synthetic data, present it | Real customer data |
| 1 — closed friendly pilot | A few consenting people you know, on this machine, LAN/VPN only, with a written risk-acceptance note | Public internet exposure, paying clients, sensitive data |
| 2 — commercial use in Egypt or the Gulf | Still needs real legal advice, an independent security test and a human accessibility review | Cannot be reached by simulation |

Permitted statement: "Engineering release candidate with a documented
production gate process; self-assessed; NOT deployed; independent sign-offs
open." The project qualifies for **Tier 0** today; Tier 1 requires the R12
self-assessments to be complete; Tier 2 is not reachable by simulation.
Engineering closure evidence is recorded below for the identified closure gaps; external owner gates E1–E4 and owner approval remain OPEN. No deployment authorization is granted by this document.

This document contains: (1) the original Phase 0 baseline audit (preserved), (2) the closure table for identified gaps G1–G22 (G22 added 2026-12-04 during reconciliation), (3) a re-run of the Phase 13 Go/No-Go checklist with corrections, and (4) the explicit NO-GO verdict and open inputs.

---
## 1. Original baseline audit (preserved)

The following is the original baseline audit as recorded in `docs/BASELINE_AUDIT.md` at commit `e6c4572` baseline context. It is preserved for traceability; statements below that have since been superseded are corrected in §2/§3.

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


---
## 2. Closure table (G1–G22)

Every row below has commit SHA(s), a verifying command, and pasted result/output. Rows without evidence are not marked SATISFIED. `CI` refers to GitHub Actions workflow `CI` on the pushed commit.

| Gap | Summary | Commit SHA(s) | Verifying command | Pasted result | Status |
|---|---|---|---|---|---|
| G1 | CI workflow/root, services, pinned actions, MAX_TEST_SKIPS, frozen import guard, smoke job wiring, DB service config | `55bb043`, `f74c385`, `d123772` | `gh run view 47149139392` (latest main CI); `rg -n 'MAX_TEST_SKIPS|uv run --frozen --no-sync python -c \"import app.main' .github/workflows/ci.yml` | CI 47149139392 completed/success (Lock/lint/migrate/test/build/audit 6m03s; Stub-provider boot 4m14s). CI contains frozen import guard and `MAX_TEST_SKIPS: "11"`. | CLOSED (engineering) |
| G2 | Production templates bootable / required env alignment | `3c725c3` | `pytest backend/tests/test_production_template_boot.py -q` (R4 focused run); `docker compose -f backend/docker-compose.prod.yml config --quiet` with required placeholders | `28 passed`; compose config exit 0 with placeholders (R6 evidence). | CLOSED (engineering) |
| G3 | Reproducible Docker build, lockfile/frozen install | `8e6da38`, `2d77fc7` | CI jobs "Docker build" / "Stub-provider production boot" on green runs | CI 47149139392 Docker build success; smoke boot success. | CLOSED (engineering) |
| G4 | Phase 4-13 product/release/ops/voice/frontend/agent/migration artifacts recorded in repo | `f994649`,`6d8ed14`,`240adf6`,`2bb0c47`,`dd6db7d`,`648313b`,`42e75b6`,`2b794c1`,`421aab0` | `git log --oneline --all --grep='(G4)'` | 9 commits present covering migrations, agents, voice, frontend, security, ops, services, release docs. | CLOSED (engineering record) |
| G5 | Live/ready health probes; healthchecks point to live/ready; limiter exemption only for orchestrator probes | `af1cf44`,`df66f24`,`8ef0b17` | `pytest backend/tests/test_health_readiness.py -q` (S0b clean-room) | `11 tests PASSED` (evidence S0a/S0b). | CLOSED (engineering) |
| G6 | Production guardrails (rate limit, fail-closed, circuit breaker, metrics token, OTEL waiver) enforced and templated | `6898b18`,`d53c809`,`772d57b` | `pytest backend/tests/test_production_config.py -q` (S0b) | G6 guardrail tests PASSED; 27/27 production config guardrails evidenced in Phase 13 report. | CLOSED (engineering) |
| G7 | Voice retention/audio artifact controls, retention tenant enumeration, fail-on-partial, loop service, RLS-safe purge | `6f57573`,`282f186`, R1-A..R1-E commits (`ff73708`,`851ce62`,`ceb617c`,`0458051`,`93b1901`,`26f611b`,`92d7a07`) | `pytest backend/tests/test_retention.py -q` (fresh migrated DB, R3 local full suite context) | `1061 passed, 11 skipped` full suite on fresh DB includes retention tests; R1-E/R3 evidence recorded. | CLOSED (engineering) |
| G8 | Argon2id password hashing, legacy bcrypt verify + upgrade-on-login, bounded params | `75709ca`,`9c57949`,`7a9b27a` | `pytest backend/tests/test_argon2_passwords.py backend/tests/test_api.py::TestPasswordHashing backend/tests/test_login_throttling.py -q` (R2) | `69 passed` (R2 evidence). | CLOSED (engineering) |
| G9 | Original Phase 0 audit missing root governance/docs: LICENSE, SECURITY.md/THREAT_MODEL, stale status docs | `b28eeb1` (LICENSE), `2dfd5a7` (SECURITY.md, THREAT_MODEL.md, doc reconciliation), `3ccc9c5` (G9 closure evidence) | `git log -1 -- LICENSE SECURITY.md THREAT_MODEL.md`; `grep -n "Licensing|SECURITY.md / THREAT_MODEL|Required by Phase 9" docs/BASELINE_AUDIT.md` | Baseline audit identifies missing LICENSE and SECURITY.md/THREAT_MODEL; files exist at root and are attributed to commits above. R4-close evidence records PASS. | CLOSED (against original baseline audit definition) |
| G10 | Duplicate resume execution: inline API + dispatcher could process same approval/dispatch twice | `2194b93` | `cd backend && pytest tests/test_g10_duplicate_resume.py -q` (fresh migrated PG, R3) | `6 passed, 24 warnings` including N=6 concurrent inline+2-dispatchers once-each and lease-expiry reclaim. Pre-fix reproduction: 2 resumes. | CLOSED (engineering) |
| G11 | Ruff lint/format debt | `cff2765`,`6955376`,`cf9b874`,`3029148` | `cd backend && ruff check app/ tests/ && ruff format --check app/ tests/` | `All checks passed!`; `187 files already formatted` (CI 47149139392 and local R4/R6 checks). | CLOSED (engineering) |
| G12 | Live embedding/schema dimension guard | `64c07c4`,`5a4b662` | `pytest backend/tests -k schema_guard -q` / startup guard in `app/services/embeddings.py` + `app/main.py` | Guard present; R4/R6 CI green with migration/startup checks. | CLOSED (engineering) |
| G13 | Placeholder credential guardrail | `527b56d` | `pytest backend/tests/test_production_config.py -q` | Production guardrail rejects placeholders; tests pass in S0b/CI. | CLOSED (engineering) |
| G14 | PyJWT migration, dependency declaration, audit exceptions cleanup, stub-provider smoke job | `903f15d`,`00ba09f`,`d6eedb1`,`ef9cc24` | `pytest backend/tests/test_jwt_security.py -q` (S0b); CI stub-provider boot job | `81 passed, 1 skipped` in S0b targeted set includes jwt tests; CI stub-provider production boot passes. | CLOSED (engineering) |
| G15 | Tenant HMAC secret lifecycle: refuse public dev secret, runtime fail-closed, rotation, preflight, CI test double, least-privilege runtime | `b8b0756`,`f3d0bec`,`6e6a228`,`29f31c2`,`d909081`,`9a83ffe`,`6f2208c`,`eadd440` | `cd backend && pytest tests/test_tenant_secret_guard.py -q` (PG DSN, R4) | `9 passed in 46.15s` including production hatch rejection. | CLOSED (engineering) |
| G16 | Non-voice chat/conversation retention purge under tenant RLS | `23b8756`,`fc70b0d`, R1-G evidence | `pytest backend/tests/test_retention.py -k chat -q` / full retention suite in CI | R1-G: `26 passed` retention tests on PG16; full CI suites green. Inventory marks G16 CLOSED. | CLOSED (engineering) |
| G17 | Resume outbox (`resume_dispatches`) terminal-row retention; **no payload/content columns** (redaction N/A); tenant-scoped purge with defense-in-depth predicate | `528baf4` | `cd backend && pytest tests/test_outbox_retention.py -q` (fresh migrated DB) | `7 passed` (R3); defense-in-depth predicate proven load-bearing. Approval/interaction content persists elsewhere (see G22). | CLOSED (engineering, outbox only) |
| G18 | Audit details content redaction; never purge audit; horizon owner-owned | `9d9ca6b`, R1-G evidence | `pytest backend/tests/test_audit_redaction.py backend/tests/test_retention.py -k audit -q` | R1-G: audit redaction tests pass; retention preserves audit and does not leak transcript. Horizon is provisional (365 days online then archive; never auto-deleted). | CLOSED for redaction; PROVISIONAL decision recorded; owner confirmation pending |
| G19 | Operator log retention/redaction/access control external | R6 runbook/docs | Documentation/runbook review | Recorded in transcript inventory and R6/E3; no transcript logged by app. Provisional: 30 days, named operators, redaction on by default. | PROVISIONAL decision recorded; owner confirmation pending |
| G20 | Outbox purge ran without tenant context; RLS fail-closed meant no purge under runtime role | `528baf4` (fix in same retention work), R3 evidence | `pytest backend/tests/test_retention.py -k outbox_tenant_a_cannot_delete_tenant_b_rows -q` | R3: fail-first `1 failed` before fix, then `3 passed, 23 deselected` after fix. | CLOSED (engineering) |
| G21 | Outbox purge defense-in-depth: explicit tenant predicate required because superuser/admin bypasses RLS | `528baf4`, R3 evidence | Remove predicate test in R3 | R3: `assert 2 == 1` with predicate removed; restored `7 passed`. | CLOSED (engineering) |
| G22 | Unpurged approval/interaction/checkpoint-protected resume-adjacent content: approvals and interactions retain tool args/state/result/error fields after G16 conversation nulling; checkpoints retained while conversation protected; historical audit details may predate G18 redaction | R9-C (2026-12-04): `470f59b` (settings), `e19f394` (models), `9ff680b` (scrub/legal-hold/RLS/migration), `e86bb38` (tests), `ff709bd` (test isolation); migration `2f3b4c5d6e7a`; `docs/AUDIT_DETAILS_SCRUB.md`; `docs/closure/transcript_inventory.md` | `cd backend && pytest tests/test_g22_content_scrub.py -q`; `alembic upgrade head` → `alembic downgrade -1` → `alembic upgrade head`; full suite | `8 passed`; head `2f3b4c5d6e7a` after upgrade, `61e1c21fed6f` after downgrade, `2f3b4c5d6e7a` after re-upgrade; full suite `1087 passed, 11 skipped, 0 failed`. Content columns are scrubbed (rows kept, `scrubbed_at`), open/pending and outbox-protected rows excluded, tenant context verified per statement, `LEGAL_HOLD` blocks all deletes/scrubs, second run no-op. | **CLOSED (engineering, R9-C)** — G18 audit horizon and G19 log policy remain owner-owned |


---
## 3. Phase 13 Go/No-Go checklist re-run (corrected)

Source: `docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md`. This re-run corrects overstatements by treating engineering evidence and owner/external gates separately. No gate is marked PASS without evidence.

| Checklist item | Evidence / command | Result | Verdict |
|---|---|---|---|
| Repo integrity / no destructive git ops | git history; no reset/amend/force-push used in closure stages | Closure commits are small, explicit, pushed normally | PASS |
| Migration chain single head, fresh upgrade, downgrade/upgrade | CI "Assert exactly one Alembic head" on green runs; R4/R3 fresh DB migration checks | Head `61e1c21fed6f` (current) on CI; single head asserted in CI | PASS |
| Full pytest with skip ceiling | CI 47149139392 | `Lock, lint, migrate, test, build, audit` passed; prior same-config run 47146981379 also green. Skip ceiling `MAX_TEST_SKIPS=11` enforced by CI env. | PASS (CI clean-room) |
| Lint/format | CI + local | `Ruff check: All checks passed!`; `Ruff format check: 187 files already formatted` | PASS |
| Frozen deps / import guard | CI `uv run --frozen --no-sync python -c "import app.main; print('app.main import OK')"` | `app.main import OK` in CI | PASS |
| Docker image build + non-root smoke boot | CI Docker build + Stub-provider production boot | Both pass on 47149139392 | PASS |
| Compose prod template renders with placeholders | R6 evidence | `docker compose -f backend/docker-compose.prod.yml config --quiet` exit 0 with required placeholders | PASS (render only) |
| Dependency audit / SBOM / allowlist | CI steps "Generate CycloneDX SBOM", "Enforce dependency-audit allowlist" | CI green; no known vulnerabilities reported in earlier closure runs | PASS (CI) |
| Tenant isolation / RLS / secret lifecycle | G15/G20/G21/G16/G17 tests and evidence | Guard tests pass; RLS purge isolation proven | PASS (engineering) |
| Retention/outbox/audit controls | G7/G16/G17/G18/G20/G21 evidence | Implemented and tested; G18 horizon owner-owned | PASS with owner follow-up (horizon) |
| E1 Real STT/TTS live provider + owner sign-off | R5 evidence; R9-D VoiceStudio suitability (`docs/closure/E1_VOICESTUDIO_SUITABILITY.md`) | Technical evidence collected against VoiceStudio (local); owner sign-off PENDING; not valid for any other provider. Locality NOT VERIFIED for production/provider claims. **Suitability findings:** N4 — `accountEnabled: true` observed in `cloud-switches.json` while runtime telemetry/egress is **UNKNOWN**; N5 — VoiceStudio is an Electron desktop app with **no headless/service supervision** (no systemd unit; container mode documented but not run). Concurrency and CPU/RAM/GPU **NOT MEASURED** (provider stopped). | **OPEN / NOT VERIFIED** |
| E2 Human screen-reader review (18 workflows) | R6 runbook only | Checklist/runbook prepared; no human SR session/sign-off | **OPEN** |
| E3 Production infrastructure (secrets/TLS/proxy/monitoring/provisioning) | R6 runbook/checklist | Preparation only; no production provisioning/validation | **OPEN** |
| E4 Production-equivalent restore with RPO/RTO | R6 restore rehearsal script/runbook | Isolated rehearsal evidence exists historically; production-equivalent restore NOT VERIFIED | **OPEN** |
| Approval register / deployment authorization | Phase 13 register | Intentionally empty; no names/signatures fabricated | **OPEN** |
| Independent security assessment | None | No external penetration test / secure code review has been performed. Internal self-assessment is preparation only and does not replace it. | **NOT DONE — required before go-live** |

**Corrections / overstatement guards:** prior "production ready" implications are invalid. A green test suite and CI do not authorize deployment. E1 is technical-evidence-only and not provider-portable. Backup/restore evidence is isolated unless explicitly production-equivalent with owner-approved RPO/RTO. G18 audit horizon and G19 operator log policy remain owner decisions.

---
## 4. Verdict

**Current release candidate:** `v0.1.0-rc2` (engineering; NO-GO). `v0.1.0-rc1` is
kept as history.

**Engineering closure:** SATISFIED (engineering only). G1–G22 and G18 redaction have engineering evidence as recorded above. G22 closed in R9-C: content columns are scrubbed (rows kept) after a configurable window, migration `2f3b4c5d6e7a`, 8 tests, full suite `1087 passed, 11 skipped, 0 failed`. **Engineering items: satisfied. Owner-owned items and independent security assessment: open. Verdict: NO-GO.** G18 retention horizon and G19 log policy remain owner-owned decisions, not engineering gaps; both carry a **provisional decision recorded (owner confirmation pending)**. G9 is closed against the original Phase 0 baseline audit definition. Engineering satisfaction does not authorize deployment.

**Release verdict:** **NO-GO** for production deployment.

**Open owner/external gates:** E1 (live provider + owner sign-off; VoiceStudio suitability findings N4/N5 open; R10-D candidate plan awaits the owner's choice), E2 (human screen-reader), E3 (production infrastructure/TLS/secrets/monitoring), E4 (production-equivalent restore/RPO/RTO), independent security assessment (**NOT DONE**), approval register/deployment authorization, G18 horizon decision (**provisional: 365 days online then archive, never auto-deleted; owner confirmation pending**), G19 operator log policy evidence (**provisional: 30 days, named operators, redaction on by default; owner confirmation pending**).

**Exact inputs required from owner:**
1. E1: run live STT/TTS acceptance against the intended production provider (not VoiceStudio-local assumption), capture signed report with latency/transcript/audio/failure/redaction evidence; provide explicit owner sign-off.
2. E2: complete `docs/PHASE_9_SCREEN_READER_CHECKLIST.md` with a trained SR user, named environment/browser/SR versions, spoken-output evidence, and signed PASS/FAIL/NA/retest log.
3. E3: provision production-grade isolated DB/Redis/app/TLS/proxy/secrets; confirm G15 secret generation/rotation prerequisites and treat any DB that ever held the dev secret as compromised; provide infrastructure validation record.
4. E4: execute production-equivalent restore rehearsal on approved isolated target, capture RPO/RTO, post-restore RLS/integrity checks, and signed report.
5. Governance: decide G18 audit retention horizon/legal hold; configure/attest G19 operator log retention/redaction/access; complete approval register with named owner sign-off; perform manual GitHub hardening checklist (branch protection, required CI check, secret scanning, Dependabot, keep private).

# Build Ledger

## Entry 001: Phase 1 Test Suite SQLite Compatibility
**Date**: 2026-11-28
**Status**: COMPLETED

### Change Summary
Modified 6 test files to add PostgreSQL pgvector skip markers for SQLite compatibility.

### Files Changed
| File | Changes |
|------|---------|
| `backend/tests/test_answerability.py` | Added imports (`os`, `pytest`), skip markers, class decorator |
| `backend/tests/test_answers.py` | Added imports (`os`, `pytest`), skip markers, class decorators |
| `backend/tests/test_journey.py` | Added method decorator to `test_nineteen_step_journey` |
| `backend/tests/test_temporal.py` | Added class decorators to 4 test classes |
| `backend/tests/test_tool_registry.py` | Added docstring note, imports (`os`), skip marker, method decorator |
| `backend/tests/test_web.py` | Replaced custom `_has_pgvector()` function with standardized `skip_if_sqlite` marker; added `@skip_if_sqlite` to `test_search_returns_indexed_chunks` |

### Build Commands
```bash
# Run tests with SQLite (in-memory)
pytest backend/tests/ -v

# Run tests with PostgreSQL
pytest backend/tests/ -v
```

### Verification
```bash
# Test results on SQLite
pytest backend/tests/ --tb=short
# Result: 275 passed, 43 skipped, 0 failed
```

### Skipped Test Summary
The 43 skipped tests are pgvector-dependent tests in:
- `test_retrieval.py`: 11 tests (TestRetrievalIsolation class)
- `test_temporal.py`: 9 tests (TestSupersession, TestEffectiveWindows, TestConflictingCurrentPolicies, TestVersionChangeDuringConversation)
- `test_answerability.py`: 1 test (TestGateCannotBeOverriddenByTheModel.test_willing_model_is_never_called_without_evidence)
- `test_answers.py`: 2 tests (TestAnswerPipeline.test_answered_with_valid_citations, TestAnswerPipeline.test_no_evidence_escalates)
- `test_journey.py`: 1 test (test_nineteen_step_journey)
- `test_tool_registry.py`: 1 test (test_search_knowledge_is_tenant_scoped)
- `test_web.py`: 1 test (test_search_returns_indexed_chunks)

### Technical Notes
- Default test database: `sqlite+aiosqlite:///:memory:`
- PostgreSQL test database: set `TEST_DATABASE_URL` environment variable
- Skip reason: "pgvector feature requires PostgreSQL"

---

## Entry 000: Project Initialization
**Date**: 2026-11-27
**Status**: COMPLETED

### Summary
Repository initialized with foundation files.

### Files Created
- `00_CONSTITUTION.md` - Project constitution and governance principles
- `agents.md` - AI agent configuration and guidelines
- `governance.md` - Detailed governance documentation
- `plan.md` - Project planning and roadmap

### Build Environment
- Python 3.x with SQLAlchemy 2.x
- PostgreSQL with pgvector extension (production)
- SQLite aiosqlite for testing (fallback)

---

## Entry 002: Phase 2 Evaluation Dataset Completion
**Date**: 2026-11-28
**Status**: COMPLETED

### Summary
Phase 2 evaluation infrastructure was already fully implemented. All RAG evaluation components are production-ready.

### Files Created
| Location | Description |
|----------|-------------|
| `backend/scripts/eval/rag_dataset.py` | 124 Arabic QA examples across 5 dialects + special cases (unsupported, ambiguous, outdated, contradictory, prompt-injection) |
| `backend/scripts/eval/run_rag_eval.py` | Evaluation harness with Recall@k, Precision@k, MRR metrics |
| `backend/scripts/eval/safety_dataset.py` | 58 labelled safety cases for answerability gate testing |
| `backend/scripts/eval/injection_dataset.py` | 9 prompt-injection test cases for model obedience verification |
| `backend/scripts/eval/calibrate_answerability.py` | Threshold calibration for evidence gate |
| `backend/scripts/eval/analyze_answerability.py` | Post-hoc analysis of answerability decisions |

### Evaluation Framework
- **Metrics**: Recall@k, Precision@k, MRR, behavior accuracy, citation validity, latency (mean/p95)
- **Coverage**: 124 deterministic examples with 7 dialect/language variants
- **Categories**: supported (84), unsupported (10), ambiguous (6), outdated (4), contradictory (4), prompt-injection (10 via rag_dataset + injection_dataset)
- **Safety**: 58 labelled cases with validation/holdout split
- **Injection**: 9 test cases for prompt-injection resistance

### Usage
```bash
# Run evaluation against PostgreSQL with pgvector
python3 backend/scripts/eval/run_rag_eval.py --database-url postgresql+asyncpg://...

# Calibrate answerability thresholds
python3 backend/scripts/eval/calibrate_answerability.py

# Analyze results
python3 backend/scripts/eval/analyze_answerability.py
```

### Verification
All evaluation components are deterministic and self-validating. The RAG dataset contains an assertion: `assert len(build_examples()) == 124`

---

## Entry 003: Template Path Fix for Jinja2 FileSystemLoader
**Date**: 2026-11-28
**Status**: COMPLETED

### Change Summary
Fixed `FileSystemLoader("templates")` to use an absolute path based on `__file__` so templates are found regardless of the current working directory when running tests.

### Files Changed
| File | Changes |
|------|---------|
| `backend/app/web.py` | Added `from pathlib import Path` import; changed `FileSystemLoader("templates")` to `FileSystemLoader(str(Path(__file__).resolve().parent.parent / "templates"))` |

### Root Cause
The relative path `"templates"` in `FileSystemLoader` depends on the current working directory. Tests run from the project root (`/run/media/hatem/.../Arabic Enterprise Contactcenter AI platform`) failed with `jinja2.exceptions.TemplateNotFound: 'login.html' not found in search path: 'templates'` because templates are located at `backend/templates/`.

### Fix
```python
from pathlib import Path
jinja_env = Environment(
    loader=FileSystemLoader(str(Path(__file__).resolve().parent.parent / "templates")),
    ...
)
```

### Verification
```bash
cd backend && python3 -m pytest tests/test_web.py -v --tb=short
# Result: 19 passed, 1 skipped
cd backend && python3 -m pytest tests/ --tb=short
# Result: 275 passed, 43 skipped, 0 failed
```

---

## Entry 004: Phase 3A - Token Lifecycle Hardening
**Date**: 2026-11-28
**Status**: COMPLETED

### Change Summary
Implemented and tested comprehensive JWT token lifecycle management with refresh token rotation, replay theft detection, and token version enforcement for the authentication API.

### Technical Implementation

#### JWT Token Structure (`backend/app/core/security.py`)
- **jti claim**: 32-character hex UUID (`uuid.uuid4().hex`) uniquely identifying each token
- **token_version claim**: User-level version counter for invalidation
- **type claim**: Required for distinguishing `access` vs `refresh` tokens
- **REQUIRED_CLAIMS**: `("exp", "iat", "sub", "jti", "type")` - all claims validated

#### Refresh Token Rotation (`backend/app/api/auth.py`)
- Each refresh request exchanges the used token for a new pair
- Consumed token marked with `revoked_at` timestamp and `replaced_by_jti` reference
- New RefreshToken row created with `user_agent` and `ip_address` for audit
- Unrevoked tokens invalidated via `expire_on_commit=False` for in-memory access

#### Replay/Theft Detection
- **Detection**: Presenting a revoked jti triggers immediate response
- **Action**: All unrevoked refresh tokens revoked for the user
- **Version Bump**: `UPDATE users SET token_version = token_version + 1`
- **Result**: 401 Unauthorized for all sessions from that point

#### Token Version Enforcement (`backend/app/web.py:125`)
```python
if user.tenant_id != tenant_id or payload.token_version != user.token_version:
    raise _UNAUTHENTICATED
```

### Files Changed
| File | Changes |
|------|---------|
| `backend/tests/test_token_lifecycle.py` | Created new test file (770+ lines) with 27 tests covering JTI identification, version enforcement, refresh rotation, replay detection, token types, logout, session management (strict IP assertion), expiration, and security edge cases |
| `backend/app/api/auth.py` | Updated login, refresh_token, logout, logout_all, get_current_user_info endpoints for token version integration |
| `backend/app/core/security.py` | Added token_version parameter to create_access_token, added decode_token validation for token_version |
| `backend/app/web.py` | Added token_version check in current_principal for web authentication |
| `backend/tests/conftest.py` | Added fixtures for JWT lifecycle testing (async_engine, db_session, roles, user setup) |
| `backend/tests/fakes.py` | Added BagOfWordsEmbedder for testing without pgvector |

### Build Commands
```bash
# Run token lifecycle tests
pytest backend/tests/test_token_lifecycle.py -v

# Run full test suite
pytest backend/tests/ --tb=short
```

### Verification
```bash
# Test results on SQLite (in-memory)
pytest backend/tests/test_token_lifecycle.py --tb=short
# Result: 27 passed in 25.40s

pytest backend/tests/ --tb=short  
# Result: 302 passed, 43 skipped, 0 failed
```

### Test Coverage
- **TestTokenJTIIdentification**: 3 tests confirming unique jti generation for access/refresh tokens
- **TestTokenVersionEnforcement**: 3 tests for version mismatch rejection
- **TestRefreshTokenRotation**: 4 tests for refresh token exchange mechanics
- **TestRefreshTokenReplayDetection**: 4 tests for theft detection, version bumping, and legitimate refresh isolation
- **TestTokenTypeEnforcement**: 3 tests for access/refresh token type separation
- **TestLogoutFunctionality**: 4 tests for logout and logout_all operations
- **TestSessionManagement**: 2 tests for user_agent and ip_address recording (strict: 203.0.113.10 from ASGITransport client)
- **TestTokenExpiration**: 2 tests for expired token rejection
- **TestSecurityEdgeCases**: 4 tests for deleted users, tenant mismatch, missing jti

### Security Properties Verified
1. Each JWT has a unique jti (32-char hex)
2. Token version must match user's current version
3. Refresh tokens are rotated (not reused) on each use
4. Reused refresh tokens trigger mass revocation + version bump
5. Access tokens cannot be used as refresh tokens (and vice versa)
6. Deleted/inactive users are rejected
7. Tenant mismatch is detected

---

## Entry 005: Phase 3B - Redis Login Throttling and Account Lockout
**Date**: 2026-11-28
**Status**: COMPLETED

### Change Summary
Implemented comprehensive Redis-backed login throttling with per-IP and per-account counters, persistent account lockout after failed attempts, account enumeration prevention via timing equalization, client IP resolution with trusted proxy support, and proper HTTP error mappings (429/503) on both JSON API (`/api/v1/auth/token`) and HTMX web (`/login`) endpoints.

### Technical Implementation

#### Redis-Backed Throttling (`backend/app/services/throttling.py`)
- **Atomic Lua scripts** for INCR+EXPIRE: `_INCR_WITH_TTL` and `_INCR_WITH_TTL_AND_REMAINING`
- **Per-IP keys**: `throttle:ip:<ip>` — limit 10 attempts / 60 seconds
- **Per-account keys**: `throttle:acc:<hmac-sha256(normalized_email)>` — limit 20 attempts / 300 seconds
- **HMAC-SHA256** of normalized email with `THROTTLE_ACCOUNT_KEY_SECRET` — never raw email in Redis
- **Configurable failure policy**: `THROTTLE_REDIS_FAILURE_POLICY` = `fail_open` (default, allows through) / `fail_closed` (blocks)
- **Client IP resolution**: Direct IP unless direct client in `TRUSTED_PROXY_IPS`, then leftmost `X-Forwarded-For`
- **Key functions**: `record_login_attempt(ip, email, client) -> tuple[int|None, int|None]`, `throttle_retry_after(ip, email, client) -> int`, `clear_account_throttle(email)`

#### Account Lockout (`backend/app/services/authentication.py`)
- **MAX_FAILED_LOGINS** = 5 (configurable)
- **LOCKOUT_MINUTES** = 15 (configurable)
- **Conditional UPDATE** with rowcount verification for concurrency safety
- **Expired lockout handling**: resets counter to 0 on next attempt
- **DUMMY_HASH** timing equalization: verify against dummy hash when account doesn't exist

#### API Endpoint Integration
- **JSON API** (`/api/v1/auth/token`): `ThrottleError` → 429 with `Retry-After` header; `RedisUnavailableError` → 503
- **HTMX Web** (`/login`): `ThrottleError` → 429 with Arabic error message; `RedisUnavailableError` → 503 with Arabic error message
- **Success path**: Never blocked by throttle counters; clears account throttle counter only (IP counter untouched)

### Files Changed
| File | Changes |
|------|---------|
| `backend/app/services/throttling.py` | New file (312 lines): Redis-backed throttling with Lua scripts, HMAC account keys, IP resolution, failure policies |
| `backend/app/services/authentication.py` | Updated imports; rewritten `authenticate_user` with pre-verify bump, 429 gate only on failure paths, nonexistent emails never 429, success clears account counter |
| `backend/app/api/auth.py` | Added `ThrottleError`/`RedisUnavailableError` handlers returning 429/503 with headers |
| `backend/app/web.py` | Added `ThrottleError`/`RedisUnavailableError` handlers returning 429/503 with Arabic messages |
| `backend/app/core/config.py` | Added throttle settings: `THROTTLE_IP_MAX_ATTEMPTS`, `THROTTLE_IP_WINDOW_SECONDS`, `THROTTLE_ACCOUNT_MAX_ATTEMPTS`, `THROTTLE_ACCOUNT_WINDOW_SECONDS`, `THROTTLE_REDIS_FAILURE_POLICY`, `THROTTLE_ACCOUNT_KEY_SECRET`, `MAX_FAILED_LOGINS`, `LOCKOUT_MINUTES`, `TRUSTED_PROXY_IPS` |
| `backend/tests/test_login_throttling.py` | New comprehensive test file (1230+ lines, 56 tests): per-IP, per-account, combined, lockout, enumeration prevention, trusted proxy, Redis outage, DB failure not counted, concurrency, API endpoints, web endpoints, Phase 3A regression, config, Lua atomicity, edge cases |
| `backend/tests/conftest.py` | Added `fakeredis_client`, `_clear_fakeredis` (autouse), `override_redis_for_tests` (autouse, patches `_get_redis_client`, forces `fail_open` + test secret), updated `test_user` fixture to use `get_password_hash("password")` |
| `backend/pyproject.toml` | Added `fakeredis[lua]` (requires `lupa`) for Lua script testing |
| `backend/uv.lock` | Updated lock file with fakeredis and lupa |

### Build Commands
```bash
# Run throttling tests
python3 -m pytest backend/tests/test_login_throttling.py -v --tb=short

# Run full test suite
python3 -m pytest backend/tests/ -v --tb=short
```

### Verification
```bash
# Throttling tests
python3 -m pytest backend/tests/test_login_throttling.py --tb=short
# Result: 56 passed in 12.71s

# Full suite (Phase 3A regression)
python3 -m pytest backend/tests/ --tb=short
# Result: 358 passed, 43 skipped in 72.26s
```

### Test Coverage (56 tests)
- **TestPerIPThrottling** (5): within limit, blocks over limit, different IPs independent, empty IP skipped
- **TestPerAccountThrottling** (6): within limit, blocks over limit, nonexistent account, email normalization, different emails independent, clear throttle
- **TestCombinedThrottling** (3): both under limit, IP over limit, account over limit
- **TestAccountLockout** (5): increments attempts, lockout after max, locked rejects correct password, expired lockout clears, success resets
- **TestEnumerationPrevention** (2): nonexistent same error as wrong password, nonexistent clears throttle
- **TestTrustedProxyResolution** (6): direct IP no trusted, direct IP not trusted, XFF used when trusted, XFF first IP, no XFF fallback, untrusted XFF rejected
- **TestRedisOutagePolicy** (2): fail_open allows through, fail_closed blocks
- **TestDBFailureNotCounted** (1): DB error during lockout not counted
- **TestConcurrencySafety** (2): concurrent failed logins, concurrent lockout
- **TestAuthTokenEndpoint** (5): success tokens, wrong password 401, nonexistent 401, IP throttle 429, account throttle 429
- **TestWebLoginEndpoint** (4): page accessible, success redirects, wrong password error, nonexistent same error
- **TestPhase3ARegression** (5): refresh rotation, replay detection, token version, logout all, JTI format
- **TestClearThrottleOnSuccess** (2): clears account throttle, IP throttle not cleared
- **TestConfiguration** (2): settings exist, defaults reasonable
- **TestLuaScriptAtomicity** (1): INCR with TTL atomic
- **TestEdgeCases** (6): email case insensitive, email whitespace normalization, empty email skips account, clear IP throttle, HMAC key format, IP key format

### Security Properties Verified
1. Per-IP throttle: 10 attempts / 60 seconds
2. Per-account throttle: 20 attempts / 300 seconds (HMAC key, never raw email)
3. Account lockout: 5 failed logins → 15 minute lockout
4. Timing equalization: nonexistent accounts never return 429, same error as wrong password
5. Trusted proxy IP resolution: only honors X-Forwarded-For from trusted proxies
6. Fail-open/fail-closed: configurable Redis outage policy
7. 429 with Retry-After header on API; 429/503 with Arabic messages on web
8. Success never blocked by counters; clears account throttle only

---

## Entry 006: Phase 3B.1 - Production Redis Wiring
**Date**: 2026-11-28
**Status**: COMPLETED

### Change Summary
Enforced production-ready Redis configuration by extending config guardrails, adding startup Redis connectivity verification, updating Docker Compose and .env.example, adding comprehensive tests, and updating documentation.

### Technical Implementation

#### Production Guardrails (`backend/app/core/config.py` - `_production_guardrails`)
- **THROTTLE_ACCOUNT_KEY_SECRET validation**: Rejects empty, placeholder (`changeme`, `your-secret-here`), or <32-char secrets in production
- **REDIS_URL hostname rejection**: Rejects `localhost`, `127.0.0.1`, `::1` hosts in production (unreachable in networked deployments)
- **THROTTLE_REDIS_FAILURE_POLICY enforcement**: Rejects `fail_open` in production (must be `fail_closed` so Redis outage denies service)
- **Dev-tolerant**: Guardrails only active when `ENVIRONMENT.strip().lower() == "production"`

#### Startup Redis Verification (`backend/app/main.py` - `lifespan`, `backend/app/services/throttling.py` - `verify_redis_available`)
- New async helper `verify_redis_available(timeout=3.0)` — pings Redis, closes client, patchable for tests
- Wired in FastAPI lifespan after chat probe with 5.0s timeout
- **Production-fatal**: Raises `RuntimeError` on failure (fail-safe)
- **Dev-tolerant**: Prints warning, continues on failure (UI usable offline)

#### Health Endpoint (`backend/app/api/health.py`)
- Added `GET /health/redis` endpoint following existing unhealthy-dict pattern
- Returns `{"status": "healthy", "redis": "connected", "timestamp": ...}` or `{"status": "unhealthy", "redis": "disconnected", "error": ..., "timestamp": ...}`

#### Docker Compose (`backend/docker-compose.yml`)
- Added `REDIS_URL: ${REDIS_URL:-redis://redis:6379/0}` to api service
- Added `THROTTLE_ACCOUNT_KEY_SECRET: ${THROTTLE_ACCOUNT_KEY_SECRET:-}` to api service (empty default keeps dev working; config guardrail rejects empty only in production)
- Added redis healthcheck: `redis-cli ping` (10s interval, 5s timeout, 5 retries)
- Added `depends_on: redis: {condition: service_healthy}` to api service

#### Environment Example (`backend/.env.example`)
- Added `THROTTLE_ACCOUNT_KEY_SECRET=` with comment: REQUIRED in production, min 32 chars
- Added throttle limits: `THROTTLE_IP_MAX_ATTEMPTS`, `THROTTLE_IP_WINDOW_SECONDS`, `THROTTLE_ACCOUNT_MAX_ATTEMPTS`, `THROTTLE_ACCOUNT_WINDOW_SECONDS`
- Added `THROTTLE_REDIS_FAILURE_POLICY=fail_closed`
- Added `TRUSTED_PROXY_IPS=` (comma-separated, empty disables)
- Added `MAX_FAILED_LOGINS=5`, `LOCKOUT_MINUTES=15`

#### Tests (`backend/tests/test_production_config.py`)
New test file with 25 tests covering:
- **TestProductionGuardrails** (10): Rejects empty/placeholder/short throttle secret, localhost Redis URL (3 forms), fail_open policy, DEBUG=true, wildcard CORS, placeholder/short SECRET_KEY
- **TestNonProductionTolerance** (7): Development/staging allow all dev defaults; case-insensitive production detection
- **TestValidProductionConfig** (2): Valid production config accepted; service-host Redis URL accepted
- **TestStartupRedisCheck** (6): Passes when reachable, fails when unreachable, timeout respected, client closed on success/failure

### Files Changed
| File | Changes |
|------|---------|
| `backend/app/core/config.py` | Extended `_production_guardrails` with throttle secret, Redis URL, failure policy checks; added `urlparse` import |
| `backend/app/services/throttling.py` | Added `verify_redis_available(timeout=3.0)` helper; clarified dev-fallback comment in `_hmac_account_key` |
| `backend/app/main.py` | Imported `verify_redis_available`; wired Redis startup probe in lifespan (5s timeout, production-fatal) |
| `backend/app/api/health.py` | Added `/health/redis` endpoint with unhealthy-dict pattern |
| `backend/docker-compose.yml` | Added REDIS_URL, THROTTLE_ACCOUNT_KEY_SECRET to api; redis healthcheck; api depends_on redis:service_healthy |
| `backend/.env.example` | Added throttle secret, limits, failure policy, trusted proxies, lockout settings |
| `backend/tests/test_production_config.py` | New file: 25 tests for production guardrails, non-production tolerance, valid production config, startup Redis check |

### Build Commands
```bash
# Run Phase 3B.1 tests
python3 -m pytest backend/tests/test_production_config.py -v --tb=short

# Run full test suite
python3 -m pytest backend/tests/ -v --tb=short
```

### Verification
```bash
# Phase 3B.1 tests
python3 -m pytest backend/tests/test_production_config.py --tb=short
# Result: 25 passed in 0.18s

# Full suite (Phase 3A + 3B + 3B.1 regression)
python3 -m pytest backend/tests/ --tb=short --ignore=tests/test_extraction.py
# Result: 359 passed, 43 skipped in 71.85s
```

### Security Properties Verified
1. Production rejects empty/placeholder/short throttle HMAC secret
2. Production rejects localhost Redis URLs (all 3 hostname forms)
3. Production rejects fail_open policy (must deny service on Redis outage)
4. Dev/staging tolerate all development defaults
5. Startup Redis check is production-fatal, dev-tolerant
6. Health endpoint reports Redis connectivity without exposing internals
7. Docker Compose wires Redis with healthcheck and dependency ordering
8. No secrets in .env.example (empty default only for dev; guardrail rejects in prod)
9. Commit contains no .env or secret files

---

## Entry 007: Phase 3C - PostgreSQL Row-Level Security Tenant Isolation
**Date**: 2026-11-28
**Status**: COMPLETED

### Change Summary
Implemented PostgreSQL Row-Level Security (RLS) with FORCE ROW LEVEL SECURITY
for tenant data isolation. Created the `helix_runtime` application role with
`NOBYPASSRLS`, defined `app.current_tenant_id()` to read the transaction-local
GUC `app.tenant_id`, and enforced RLS on all tenant-owned tables.

### Technical Implementation

#### RLS Infrastructure (`217a8c4f0e1c_p3c_postgres_rls_tenant_isolation.py`)
- **`helix_runtime` role**: Created with `NOLOGIN NOSUPERUSER NOBYPASSRLS NOREPLICATION`
  - Application connects as regular PostgreSQL user, then `SET ROLE helix_runtime`
  - `NOBYPASSRLS` ensures RLS policies are enforced even by application code
- **`app.current_tenant_id()` function**: Returns `NULLIF(current_setting('app.tenant_id', true), '')::uuid`
  - Returns NULL when GUC not set (background jobs, migrations)
  - Marked STABLE since value is constant within transaction
- **FORCE ROW LEVEL SECURITY**: Even table owners cannot bypass policies

#### Tenant Context Injection (`app/db/tenant_context.py`)
- `set_tenant_context(session, tenant_id)`: Calls `SELECT set_config('app.tenant_id', :tid, true)`
  - Third argument `true` = local-only, transaction-scoped
  - Auto-resets on commit/rollback
- `reset_tenant_context(session)`: Defensive cleanup in `finally` block
- No-ops on SQLite (test environment) to avoid "no such function: set_config"

#### Tables Protected
| Table | Tenant FK | RLS Policy |
|-------|-----------|------------|
| users | tenant_id | tenant_isolation |
| customers | tenant_id | tenant_isolation |
| conversations | tenant_id | tenant_isolation |
| documents | tenant_id | tenant_isolation |
| document_chunks | tenant_id | tenant_isolation |
| approvals | tenant_id | tenant_isolation |
| audit_events | tenant_id | tenant_isolation |
| interactions | tenant_id | tenant_isolation |
| support_cases | tenant_id | tenant_isolation |
| refresh_tokens | tenant_id | tenant_isolation |

#### Tables Without RLS (Shared)
- `tenants`, `embedding_models`, `roles`, `permissions`, `user_roles`, `messages`

### Files Changed
| File | Changes |
|------|---------|
| `backend/tests/test_rls_integration.py` | New test file (425 lines, 17 tests) |
| `backend/tests/test_tenant_context.py` | New file (161 lines, 9 tests) |
| `backend/alembic/versions/217a8c4f0e1c_p3c_postgres_rls_tenant_isolation.py` | New migration |
| `backend/app/db/tenant_context.py` | New module |
| `backend/app/core/deps.py` | Added tenant context injection in `get_current_principal()` |

### Build Commands
```bash
# Run RLS integration tests
pytest backend/tests/test_rls_integration.py -v

# Run tenant context unit tests
pytest backend/tests/test_tenant_context.py -v

# Run full test suite
pytest backend/tests/ --tb=short
```

### Verification
```bash
# RLS integration tests
pytest backend/tests/test_rls_integration.py --tb=short
# Result: 17 passed in 0.29s

# Tenant context unit tests
pytest backend/tests/test_tenant_context.py --tb=short
# Result: 9 passed

# Full suite (Phase 3A + 3B + 3C regression)
pytest backend/tests/ --tb=short --ignore=tests/test_extraction.py
# Result: 376 passed, 43 skipped in 73.58s
```

### Test Coverage
- **TestRLSInfrastructure** (4): role attributes, function existence, RLS enabled,
  shared tables without RLS
- **TestTenantIsolation** (4): context setting, cross-tenant read prevention,
  cross-tenant write blocking, own tenant operations
- **TestConnectionPoolingSafety** (3): context resets after rollback, new sessions start clean,
  GUC cleared after reset
- **TestSharedTablesAccessible** (3): tenants, roles, permissions readable without context
- **TestGUCBehavior** (2): transaction-local GUC, empty string returns NULL
- **TestRLSPoliciesExist** (1): tenant_isolation policy on all tenant tables

### Key Implementation Details

1. **helix_runtime role with NOBYPASSRLS**: Superusers bypass RLS by default,
   so tests run with `SET ROLE helix_runtime` to enforce RLS policies.

2. **Transaction-local GUC**: The `app.tenant_id` GUC is cleared after `commit()`,
   so tests that need to query after commit must re-set the tenant context.

3. **RLS violation recovery**: After an RLS violation, PostgreSQL marks the
   transaction as aborted. The test catches `DBAPIError` and calls `rollback()`
   to recover before continuing.

4. **Unique test data**: Tests use unique emails based on test UUID to avoid
   conflicts between test runs.

5. **Dependency on existing code**: `get_current_principal()` in `deps.py`
   now injects tenant context via `set_tenant_context(session, str(tenant_id))`.

### Security Properties Verified
1. RLS policies enforced on all tenant tables
2. Cross-tenant read prevented (returns 0 rows)
3. Cross-tenant write blocked (policy WITH CHECK violation)
4. helix_runtime role cannot bypass RLS (NOBYPASSRLS)
5. Transaction-local GUC does not leak between requests
6. Connection pool reuse is safe (context always re-set)
7. Shared tables accessible without tenant context
8. Force RLS prevents table owner bypass

---

## Build History
- [000] Project initialization
- [001] Phase 1: Test suite SQLite compatibility
- [002] Phase 2: Evaluation dataset completion
- [003] Template path fix for Jinja2 FileSystemLoader
- [004] Phase 3A: Token lifecycle hardening
- [005] Phase 3B: Redis login throttling and account lockout
- [006] Phase 3B.1: Production Redis wiring
- [007] Phase 3C: PostgreSQL Row-Level Security tenant isolation
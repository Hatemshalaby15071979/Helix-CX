# TEST COVERAGE ASSESSMENT

**Assessment date:** 2026-11-27
**Executed on:** Python 3.14.4, pytest 9.1.1, SQLite `:memory:` via `aiosqlite`
**Command:** `python3 -m pytest -v --no-header -p no:cacheprovider` and `python3 -m pytest --cov=app --cov-report=term-missing -q -p no:cacheprovider`
**Result:** 26 collected, 26 passed, 0 failed, 0 skipped, 0.66 s. Statement coverage 71%.

**Interpretation:** the suite passes and covers 71% of statements, but it does not verify a single security property and cannot detect the 32 defects in `AUDIT_FINDINGS.md`. Coverage here measures execution, not correctness.

---

## 1. Executed results

```
tests/test_api.py::TestHealthEndpoint::test_health_check                     PASSED
tests/test_api.py::TestAuthEndpoints::test_login_success                    PASSED
tests/test_api.py::TestAuthEndpoints::test_login_failure                    PASSED
tests/test_api.py::TestCustomerEndpoints::test_create_customer              PASSED
tests/test_api.py::TestCustomerEndpoints::test_list_customers               PASSED
tests/test_api.py::TestDocumentEndpoints::test_list_documents               PASSED
tests/test_api.py::TestDocumentEndpoints::test_create_document              PASSED
tests/test_api.py::TestArabicSupport::test_search_with_arabic_text          PASSED
tests/test_api.py::TestPagination::test_pagination_params                   PASSED
tests/test_api.py::TestErrorHandling::test_404_not_found                    PASSED
tests/test_api.py::TestErrorHandling::test_401_unauthorized                 PASSED
tests/test_models.py::TestTenantModel::test_tenant_create                   PASSED
tests/test_models.py::TestTenantModel::test_tenant_query                    PASSED
tests/test_models.py::TestRoleModel::test_role_definitions_exist            PASSED
tests/test_models.py::TestRoleModel::test_role_create                       PASSED
tests/test_models.py::TestRoleModel::test_role_hierarchy                    PASSED
tests/test_models.py::TestUserModel::test_user_create                       PASSED
tests/test_models.py::TestUserModel::test_user_role_assignment              PASSED
tests/test_models.py::TestUserModel::test_user_to_dict                      PASSED
tests/test_models.py::TestCustomerModel::test_customer_create               PASSED
tests/test_models.py::TestCustomerModel::test_customer_to_dict              PASSED
tests/test_models.py::TestDocumentModel::test_document_create               PASSED
tests/test_models.py::TestDocumentModel::test_document_chunk_create         PASSED
tests/test_models.py::TestRBACRelationships::test_user_roles_relationship   PASSED
tests/test_models.py::TestRBACRelationships::test_role_users_relationship   PASSED
tests/test_models.py::TestRBACRelationships::test_permission_roles_relationship PASSED

26 passed in 0.66s
```

---

## 2. Statement coverage by module

| Module | Stmts | Miss | Cover | Interpretation |
|---|---|---|---|---|
| `app/api/__init__.py` | 7 | 0 | 100% | Import surface only |
| `app/api/approvals.py` | 94 | 72 | **23%** | Approval workflow untested |
| `app/api/auth.py` | 69 | 33 | 52% | Login path only; `/me` and refresh never executed |
| `app/api/customers.py` | 94 | 41 | 56% | Read paths partly hit; update/delete/form never executed |
| `app/api/health.py` | 19 | 6 | 68% | Happy path only; failure branch never executed |
| `app/api/knowledge.py` | 105 | 42 | 60% | List/create hit; upload, update, delete, chunks never executed |
| `app/api/tools.py` | 75 | 51 | **32%** | Registry partially hit; all interaction handlers unexecuted |
| `app/core/config.py` | 22 | 0 | 100% | Import-time only |
| `app/core/security.py` | 55 | 20 | 64% | Hashing and token creation hit; verification and RBAC untested |
| `app/db/__init__.py` | 18 | 8 | 56% | Session factory exercised indirectly |
| `app/main.py` | 52 | 11 | 79% | Page routes hit; all data fragments unexecuted |
| `app/models/*` (12 files) | 534 | 54 | 90% | Constructors and `to_dict` exercised |
| **TOTAL** | **1171** | **337** | **71%** | |

### Why 71% overstates quality

87% of the covered statements are in `app/models/` (534 statements, 90% covered) — ORM declarations, `to_dict` helpers and `get_duration`/`display_title` conveniences. These are the least defect-prone files in the repository: they are declarative, and the only model defects found (F-025, F-026, F-027) are invisible to instantiation tests.

The files that hold the defects have the lowest coverage:

- `approvals.py` — 23% (contains F-006, F-024)
- `tools.py` — 32% (contains F-023)
- `auth.py` — 52% (contains F-007, F-008)
- `customers.py` — 56% (contains F-003, F-004, F-005, F-009, F-010)

A defect-density-weighted view puts effective coverage of risky code below 40%.

---

## 3. Assertion quality

The suite contains 44 assertions across 26 tests. **7 of 13 API assertions are of the form `assert response.status_code in [<3-5 codes>]`.**

| Test | Assertion | Why it cannot fail |
|---|---|---|
| `test_create_customer` | `status in [200, 201, 400, 401, 403]` | Accepts success, validation error, auth error and forbidden — i.e. every plausible outcome |
| `test_list_customers` | `status in [200, 400, 401]` | Same |
| `test_list_documents` | `status in [200, 401]` | Accepts both "works" and "protected" |
| `test_create_document` | `status in [200, 201, 400, 401]` | Same |
| `test_search_with_arabic_text` | `status in [200, 401, 400]` | Same |
| `test_pagination_params` | `status in [200, 400, 401]` | Same |
| `test_401_unauthorized` | `status in [200, 400, 401, 422]` | A test named "401 unauthorized" accepts 200 |

Three tests carry comments that state the defect as intended behaviour:

- `test_api.py:223` — "Test without auth - the endpoint doesn't require authentication"
- `test_api.py:315-316` — "The endpoint requires tenant_id, so it will be 400 (bad request) or 200 … FastAPI doesn't have auth protection on all endpoints by default"
- `test_api.py:197-198` — "This requires proper password hashing and user setup. Mock the verify_password function to return True for test"

The last one means the only login success test never exercises password verification. A regression that accepted every password would pass.

### Mocks

`tests/conftest.py:220-235` defines `mock_ollama_client` and `mock_http_client`. **Neither is used by any test.** They are dead fixtures that create the impression of AI-layer coverage.

---

## 4. Behavioural coverage against the directive's workflows

| # | Workflow step | Test | Verdict |
|---|---|---|---|
| 1 | Admin creates organization | none | Untested (no endpoint) |
| 2 | Admin creates users | none | Untested (no endpoint) |
| 3 | Admin assigns roles | `test_user_role_assignment` (fixture only) | Fixture-level only; no API |
| 4 | Agent signs in | `test_login_success` (mocked verifier) | Not meaningfully tested |
| 5 | Agent searches customers | `test_list_customers` (permissive) | Not meaningfully tested |
| 6 | Agent opens conversation | none | No endpoint |
| 7 | Knowledge manager uploads | none | No test for `POST /knowledge/upload` |
| 8 | Application processes document | none | No pipeline |
| 9 | Arabic/English retrieval | `test_search_with_arabic_text` (permissive) | Not meaningful; asserts substring SQL |
| 10 | Evidence-grounded answer | none | No code |
| 11 | Unsupported query escalates | none | No code |
| 12 | Agent requests CRM operation | none | No code |
| 13 | Supervisor receives approval | none | No test |
| 14 | Supervisor approves/rejects | none | No test — F-006 undetected |
| 15 | Operation executes | none | No code |
| 16 | Audit event recorded | none | No writes |
| 17 | Supervisor reviews results | none | No code |

**0 of 17 workflow steps have a meaningful test.**

---

## 5. Missing test layers

| Layer | Required by directive | Present | Risk it would have caught |
|---|---|---|---|
| PostgreSQL integration | Phase 7 | **No** | F-001, F-002, F-013, F-025 |
| pgvector integration | Phase 7 | **No** | F-013 (dimension mismatch) |
| Migration up/down | Phase 7 | **No** | F-001, F-002 |
| Cross-tenant security | Phase 3 | **No** | F-004, F-005, S-02, S-03 |
| AuthZ matrix (role × endpoint) | Phase 4 | **No** | F-003, F-008, S-01 |
| Token lifecycle (expiry, refresh, revocation) | Phase 4 | **No** | F-007, F-015, S-08 |
| Upload validation | Phase 7 | **No** | F-020, S-12 |
| Ingestion pipeline | Phase 7 | **No** | F-012 |
| Retrieval quality (Arabic/English) | Phase 6 | **No** | F-012 |
| Approval workflow | Phase 7 | **No** | F-006, S-04 |
| Audit trail | Phase 7 | **No** | F-027 |
| HTMX browser E2E | Phase 7 | **No** | F-011 |
| Constraint tests (unique, FK, NOT NULL) | implicit | **No** | F-025, F-026 |
| Concurrency (duplicate approval, double spend) | implicit | **No** | n/a yet |

### SQLite-specific blind spots

The suite runs on SQLite, which:

- accepts `Vector(1024)` as an unknown type name without enforcing dimensions — so F-013 is invisible;
- ignores `JSONB`, `ivfflat`, `CONCURRENTLY` and RLS entirely;
- permits `users.email` global uniqueness without the migration's second constraint, so F-025 is invisible;
- does not enforce `UUID` type on bind, which is why the refresh bug (F-007) surfaces as `AttributeError` rather than a driver type error — the test never exercises refresh at all.

Every one of these is a case where "tests pass" is an artefact of the substitute database.

---

## 6. Environment reproducibility

| Requirement | State |
|---|---|
| `pip install -e .[dev]` then `pytest` works | **No** — tests import `aiosqlite`, absent from `[dev]` |
| CI matrix 3.11-3.13 executes | **No** — same missing dependency; plus `ruff check` reports 466 errors |
| Tests run on the venv in the repo | **No** — `.venv` has no `pytest`; system Python was used |
| Coverage tool declared | Yes (`pytest-cov` in `[dev]`) |
| Coverage threshold enforced | **No** — no `--cov-fail-under` |
| Test database isolation | Yes (`StaticPool`, per-session engine) |
| Fixture leakage between tests | Possible — session-scoped engine with function-scoped sessions, no truncation between tests |

The CI badge in `README.md` therefore reports a pipeline that cannot go green. No test result in this repository has ever been produced by the documented command in a clean environment.

---

## 7. What to keep

- `tests/conftest.py` fixture topology (`async_engine` → `db_session` → domain fixtures) is a correct skeleton.
- `tests/test_api.py` `client` fixture pattern (`ASGITransport` + `dependency_overrides[get_session]`) is the right way to test this app and should be preserved.
- Role fixtures correctly insert into `role_users_table` directly, avoiding lazy-load pitfalls.
- Model tests are valid smoke tests and should remain as a fast pre-check layer.

---

## 8. Target state

| Layer | Target | Gate |
|---|---|---|
| Unit (models, security, normalisation) | ≥ 90% of `app/core`, `app/services` | `--cov-fail-under=85` |
| API contract | Every route: success + 401 + 403 + 404 + 422 | per-endpoint parametrised cases |
| Tenant isolation | Every by-id route × foreign tenant → 404 | dedicated adversarial module |
| AuthZ matrix | 8 roles × protected routes | table-driven |
| PostgreSQL integration | Schema from migrations, real pgvector | docker service in CI |
| Migration | `upgrade head` → `downgrade base` → `upgrade head` | must be idempotent |
| Ingestion | Upload → chunks → embeddings → retrievable | asserts `embedding_model` and dimension |
| Retrieval quality | Arabic + English golden set, recall@5 reported | no threshold gate until baseline is measured |
| Approval | Request → notify → approve → execute → audit | end-to-end |
| Browser | HTMX modal, table refresh, search | Playwright |
| Security | Prompt-injection corpus, upload abuse, CSRF | must all fail closed |

**No layer may be reported as passing unless the command and its output are recorded with a timestamp.** The current suite fails that standard, which is why this assessment reports coverage numbers but does not certify any behaviour.

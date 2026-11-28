# SECURITY FINDINGS

**Audit date:** 2026-11-27
**Method:** source review of all 33 Python files and 10 templates, plus 19 executed runtime probes (`scripts/audit/phase1_probe.py`).
**Scope note:** this is an application-level review. No penetration test was performed against a live PostgreSQL instance because the schema cannot be created (F-001) and no deployment exists.
**Verdict:** the application is **not safe to expose to any network**. It has no authorization model, accepts tenant identity from the client, and persists approval decisions without an approver.

---

## 0. Risk summary

| ID | Finding | Severity | Exploitable without credentials |
|---|---|---|---|
| S-01 | No authentication on business endpoints | Critical | Yes |
| S-02 | Tenant identity accepted from client input | Critical | Yes |
| S-03 | IDOR across tenants on read/update/delete | Critical | Yes |
| S-04 | Approval decision accepted from any caller; approver not persisted | Critical | Yes |
| S-05 | Placeholder JWT secret accepted in production | Critical | Conditional |
| S-06 | Mass assignment on create/update | High | Yes |
| S-07 | `/me` and refresh broken → authorization layer cannot be built on them | High | n/a |
| S-08 | No token revocation, no refresh rotation ledger | High | Conditional |
| S-09 | No login throttling or account lockout | High | Yes |
| S-10 | CORS `*` with credentials, configured allow-list ignored | High | Yes |
| S-11 | No CSRF protection on state-changing form routes | High | Yes |
| S-12 | Upload accepts any size, type and name | High | Yes |
| S-13 | Embedding vectors exposed in API responses | Medium | Yes |
| S-14 | Internal exception text returned to clients | Medium | Yes |
| S-15 | No security headers (CSP, HSTS, X-Frame-Options, Referrer-Policy) | Medium | n/a |
| S-16 | No PostgreSQL Row-Level Security; single unrestricted DB role | High | n/a |
| S-17 | Unused dependency surface (`langgraph`, `langchain`, `ollama`) | Low | n/a |
| S-18 | External CDN assets; no offline integrity strategy | Medium | n/a |
| S-19 | No security logging or alerting | Medium | n/a |
| S-20 | Prompt-injection and tool-abuse controls absent (no LLM code yet) | High (latent) | n/a |

---

## 1. Authentication

### S-01 — No authentication on business endpoints (Critical)

`app/api/customers.py`, `knowledge.py`, `tools.py`, `approvals.py` declare no security dependency. `app/main.py` HTML routes declare none either.

Evidence:

```
GET /api/v1/customers?tenant_id=<t>   (no Authorization header)
→ 200  {"rows": 1}
```

Exploit: any unauthenticated HTTP client can enumerate, create, modify and delete every customer, document, interaction and approval in the system.

Why the test suite did not catch it: `tests/test_api.py:223` comments "Test without auth - the endpoint doesn't require authentication" and `:309-317` accepts `200` as a valid outcome for a "401 unauthorized" test. The suite documents the vulnerability as expected behaviour.

### S-07 — Identity resolution is broken (High)

`GET /api/v1/me` returns `401` for a freshly issued, cryptographically valid access token (`ME_WITH_VALID_ACCESS_TOKEN`). `TokenData(**payload)` cannot read the `sub` claim.

`POST /api/v1/token/refresh` returns `401` for a valid refresh token:

```
Invalid refresh token: (builtins.AttributeError) 'str' object has no attribute 'hex'
[SQL: SELECT users.id, users.tenant_id, ...]
```

Two consequences: (a) no session survives 30 minutes; (b) the SQL statement and driver exception are returned to the caller, disclosing the user table shape.

### S-08 — No revocation or rotation ledger (High)

`app/api/auth.py` issues stateless HS256 tokens with no `jti`, no `token_version`, no denylist. Consequences:

- Logout is impossible; there is no endpoint and no state to clear.
- Disabling a user (`is_active = False`) does not invalidate an outstanding access token.
- Changing a user's roles does not take effect until the token expires, because `roles` is embedded at issue time (`auth.py:113`).
- A rotated refresh token remains valid for 7 days; replay is undetectable.
- The refresh token is transmitted as a **query parameter**, so it is recorded by reverse proxies, browser history and referrer headers.

### S-09 — No login throttling or lockout (High)

`failed_login_attempts` and `locked_until` exist on `User` and are never read or written. `REDIS_URL` is configured and unused. `POST /api/v1/token` therefore permits unbounded online guessing, and the schema implies protection that does not exist.

Additionally, `login()` looks up the user by email **without a tenant predicate** and does not check `is_active` before issuing tokens.

### S-05 — Placeholder secret (Critical)

`app/core/config.py:44-47` defaults `SECRET_KEY` to `"change-this-in-production"`; `docker-compose.yml:43` passes the same literal as a fallback; `.env.example:13` ships it. No startup validation, no length requirement, no environment gate.

Exploit: if a deployment omits the variable (the documented quick start copies `.env.example`), an attacker mints an arbitrary token:

```python
jwt.encode({"sub": "<any-uuid>", "tenant_id": "<any>", "roles": ["superadmin"]},
           "change-this-in-production", algorithm="HS256")
```

Because S-01 means tokens are not even required today, this is a *future* critical: it becomes live the moment authentication is enforced.

---

## 2. Authorization and tenant isolation

### S-02 — Tenant identity from client input (Critical)

Nine locations accept tenant scope from the request:

| File | Line | Parameter |
|---|---|---|
| `app/api/customers.py` | 46 | query `tenant_id` |
| `app/api/customers.py` | 92 | body `tenant_id` |
| `app/api/knowledge.py` | 50, 70 | query `tenant_id` |
| `app/api/knowledge.py` | 130 | body `tenant_id` |
| `app/api/knowledge.py` | 149 | query `tenant_id` |
| `app/api/approvals.py` | 39, 79 | query/body `tenant_id` |
| `app/main.py` | 97, 108, 120, 134 | query/form `tenant_id`, defaulted to a hardcoded UUID |

The JWT contains a `tenant_id` claim (`auth.py:113`) that no handler reads. The two values are never compared.

Evidence: `CREATE_CUSTOMER_NO_AUTH` → `201`, response `tenant_id` equals the body value.

### S-03 — Cross-tenant object access (Critical)

Handlers that fetch by primary key without a tenant predicate:

| Handler | File:line | Evidence |
|---|---|---|
| `get_customer` | `customers.py:71-83` | `IDOR_CUSTOMER_READ` → 200 with Tenant B row |
| `update_customer` | `customers.py:159-180` | same predicate |
| `delete_customer` | `customers.py:183-198` | same predicate |
| `get_document` | `knowledge.py:95-107` | `IDOR_DOCUMENT_READ` → 200, `"Tenant B secret"` |
| `get_document_chunks` | `knowledge.py:110-121` | no parent-document check at all |
| `update_document` | `knowledge.py:176-198` | same predicate |
| `delete_document` | `knowledge.py:201-225` | same predicate |
| `get_interaction` | `tools.py:270-282` | same predicate |
| `update_interaction_status` | `tools.py:285-306` | same predicate |
| `get_approval` | `approvals.py:58-70` | same predicate |
| `approve_request` | `approvals.py:95-121` | same predicate |
| `reject_request` | `approvals.py:124-150` | same predicate |
| `delete_approval` | `approvals.py:153-171` | same predicate |

`list_interactions` (`tools.py:201-226`) is worse in a different way: `tenant_id` is optional, and when omitted the query returns **every tenant's rows**.

UUIDs are not authorization. The 128-bit identifier space limits guessing but does not prevent leakage through logs, exports, list endpoints, referrers, or a compromised client.

### S-04 — Approval forgery (Critical)

`POST /api/v1/approvals/{id}/approve?approver_id=<uuid>`:

- requires no credentials;
- takes the approver identity from a query parameter;
- does not verify that the approval belongs to the caller's tenant;
- does not verify that the caller holds `supervisor`/`admin`;
- does not verify that the approver is not the requester;
- writes `approved_by`, which is not a column, so `approver_id` remains `NULL`.

Evidence: `CROSS_TENANT_APPROVE` → `200`; `APPROVAL_PERSISTENCE` → `{"status": "approved", "approver_id": null}`.

Impact on the product's central control: the approval gate can be satisfied by anyone, and the resulting record cannot distinguish an authorised approval from an unauthorised one. Rejection has the same defects plus three non-existent columns.

### S-06 — Mass assignment (High)

`Customer(**body)`, `Document(**body)`, `Interaction(**body)`, `Approval(**body)` at `customers.py:109`, `knowledge.py:138`, `tools.py:262`, `approvals.py:87`. `update_customer` (`customers.py:173-175`) `setattr`s any field except `id`.

Attack surface: `tenant_id` (move a record between tenants), `embedding` (inject a chosen vector to manipulate retrieval), `status` (forge `approved`), `is_active`, `created_by` (forge authorship), `approval_id` on an interaction.

### S-16 — No Row-Level Security (High)

No `ENABLE ROW LEVEL SECURITY`, no policy, no `SET LOCAL app.tenant_id`, no restricted application role. The application connects as the database owner in compose (`POSTGRES_USER`), which bypasses RLS even if policies were added.

Therefore tenant isolation depends entirely on hand-written predicates, and 13 of them are missing (S-03). A single forgotten `WHERE` clause is a full data breach; this is precisely the failure class RLS exists to make impossible.

---

## 3. Input handling

### S-12 — Upload validation absent (High)

`knowledge.py:146-173`:

| Control | Status |
|---|---|
| Size limit before read | **Absent** — `await file.read()` buffers the entire body |
| Extension allow-list (server-side) | **Absent** — only the HTML `accept` attribute, which is advisory |
| MIME / magic-byte validation | **Absent** |
| Filename sanitisation | **Absent** — stored verbatim in `documents.file_name` |
| Duplicate / checksum | **Absent** |
| Content decoding | UTF-8 with `errors="replace"` for PDF/DOCX/XLSX, which the form offers → mojibake |
| Virus scan hook | **Absent** |
| Authorship | `created_by` never set |

Path traversal is not exploitable *today* only because no file is written to disk. The moment content is stored on the filesystem or S3 with the supplied filename, `../../` becomes live. This must be fixed before storage is added, not after.

### SQL injection — verified absent

All queries use SQLAlchemy expression language with bound parameters. `ILIKE f"%{query}%"` (`knowledge.py:76`, `customers.py:56`, `tools.py:238`) passes the pattern as a **bound parameter**, so `%` and `_` can alter matching but cannot break out of the statement. This is a correctness issue (wildcard injection), not injection. Recorded as a verified negative.

### XSS — partially mitigated

Jinja2 autoescaping is enabled for `html`/`xml` (`main.py:25`), and no template uses `|safe`. Verified: `grep -rn "|safe" templates/` returns nothing. However:

- `hx-on="htmx:responseError:alert('Error saving customer')"` embeds JavaScript in attributes; future interpolation of server data into these handlers would be injectable.
- `customers-table.html:21` renders `customer.email` inside `mailto:{{ customer.email }}` — autoescaped, so no breakout, but no scheme validation either.
- `bleach` is declared as a dependency and never used, so there is no defence-in-depth for any future rich-text field.

### S-11 — No CSRF protection (High)

`POST /customers/create` and `POST /knowledge/upload` accept form-encoded bodies with no token, no `Origin`/`Sec-Fetch-Site` check, and no authentication. Any page can submit them. Once authentication is added, the same routes become CSRF vectors unless a token or `SameSite` policy is introduced at the same time.

### S-10 — CORS misconfiguration (High)

`main.py:52-60` (and duplicated at `:159-167`):

```python
allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"]
```

`BACKEND_CORS_ORIGINS` is defined in settings and ignored. With credentials allowed, Starlette reflects the request origin, so any site can issue credentialed cross-origin requests. The middleware is registered twice, which compounds header handling.

---

## 4. Disclosure

### S-13 — Embedding vectors in responses (Medium)

`Customer.to_dict()` (`customer.py:65-79`) and `document_to_dict()` (`knowledge.py:30-41`) copy every non-underscore attribute, including `embedding`. A 1024-dimension float list serialises to roughly 20 KB per row; a 100-row page is ~2 MB. Beyond bandwidth, published embeddings permit approximate text reconstruction and enable adversarial retrieval manipulation.

### S-14 — Exception text returned to clients (Medium)

- `auth.py:158`: `detail=f"Invalid refresh token: {str(e)}"` → returns SQL text and driver errors (observed in probe output).
- `health.py:38-43`: returns `str(e)` from a database connection failure, which can include host, port and user.

### S-15 — Security headers absent (Medium)

No `Content-Security-Policy`, `Strict-Transport-Security`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` or `Permissions-Policy`. The application is framable (clickjacking), and the absence of CSP means any future injection has no second line of defence. The external-CDN design also forces `script-src` to allow two third-party origins.

### S-19 — No security logging (Medium)

No structured logging, no auth-failure logging, no tenant-id in logs, no alerting. `echo=settings.DEBUG` prints SQL (including parameter values) to stdout in development and would print production data if `DEBUG` were left `true` — which is the default.

---

## 5. AI-specific risks

### S-20 — Prompt injection and tool abuse unmitigated (High, latent)

No LLM code exists, so these are architectural requirements rather than live vulnerabilities. They are recorded now because the remediation plan must not add an LLM path without them:

| Control | Required | Present |
|---|---|---|
| Treat retrieved text as untrusted data, never as instructions | Yes | n/a |
| Separate system / retrieved / user message channels | Yes | n/a |
| Tool allow-list bound to the caller's role and tenant | Yes | n/a — no dispatcher exists |
| Tool arguments validated against a schema, not free-form | Yes | n/a |
| Approval required for state-changing tools | Yes | Model exists; enforcement does not (S-04) |
| Per-tenant tool permissions | Yes | n/a |
| Output citation bound to retrieved chunk ids | Yes | n/a |
| Refusal when retrieval confidence is low | Yes | n/a |
| No tool execution from model output without server-side re-authorisation | Yes | n/a |

The `TOOL_DEFINITIONS` schema (`tools.py:31-183`) includes `tenant_id` as a **model-supplied parameter** for `knowledge_search`, `customer_lookup` and `audit_interaction`. If a dispatcher is implemented naively, the model will be able to choose which tenant to read — S-02 re-entering through the AI layer.

---

## 6. Supply chain and deployment

### S-17 — Unused dependency surface (Low)

`pyproject.toml` declares `langgraph`, `langchain`, `ollama` (three large trees with transitive dependencies) and imports none of them. `bleach` is declared and unused. `redis` is used in configuration but not declared. Every unused package is attack surface with no compensating function.

### S-18 — External CDN assets (Medium)

`base.html` loads HTMX, Bootstrap CSS/JS and Bootstrap Icons from `unpkg.com` and `cdn.jsdelivr.net`. No SRI hashes, no pinned versions beyond the URL, no vendored fallback. For an on-premise Arabic contact-centre deployment — the stated target — this means:

- no styling or interactivity without egress;
- third-party script execution inside the operator's network;
- a supply-chain dependency on two CDNs for the admin console.

### Deployment defaults

| Default | Value | Risk |
|---|---|---|
| `DEBUG` | `true` | SQL echo in production logs |
| `ENVIRONMENT` | `development` | No branch on it; no production hardening path |
| `SECRET_KEY` | `change-this-in-production` | S-05 |
| `POSTGRES_PASSWORD` | `ecc_secure_password` | Weak default in compose |
| pgAdmin | published on `:5050`, password `admin` | Administrative console exposed with a default credential |
| Postgres | published on `:5432` | Database reachable from the host network |
| Ollama | published on `:11434` | Unauthenticated model server exposed |
| Redis | published on `:6379`, no auth | Unauthenticated cache/session store exposed |

Compose publishes every backing service to the host. For a local development stack this is convenient; for anything else it is a wide perimeter.

---

## 7. Verified negatives

Recorded so remediation does not "fix" what is already correct:

| Property | Evidence |
|---|---|
| No SQL string interpolation | All queries use bound parameters via SQLAlchemy expression language |
| Jinja2 autoescape enabled for HTML | `main.py:24-27` |
| No `|safe` filter in templates | `grep -rn "\|safe" templates/` → no matches |
| bcrypt used for passwords | `security.py:14` `CryptContext(schemes=["bcrypt"])` |
| JWT algorithm pinned on verify | `jwt.decode(..., algorithms=[ALGORITHM])` — prevents `alg: none` |
| Access/refresh distinguished by claim | `security.py:40,52` |
| Container runs as non-root | `Dockerfile:20,43` |
| `search` route ordered before `{id}` | `knowledge.py:66,95` — avoids path shadowing |
| No hardcoded production credentials | Only documented placeholders; no real secrets in the tree |

---

## 8. Required remediation, by severity

**Before any network exposure (P0):**

1. Add an authentication dependency to every business router; deny by default.
2. Derive tenant from the verified token only; delete every `tenant_id` query/body parameter.
3. Add a tenant predicate to every by-id query; make it a service-layer invariant, not a handler convention.
4. Fix `TokenData`/`sub` resolution and the refresh UUID comparison (S-07), then re-test S-08 and the "refresh as access" path.
5. Replace `approved_by`/`approval_comment`/`rejected_*` with `approver_id`/`approver_notes`; take the approver from the token; forbid self-approval; require `supervisor` or above.
6. Reject placeholder secrets and `DEBUG=true` when `ENVIRONMENT=production`.
7. Restrict CORS to `BACKEND_CORS_ORIGINS`, register the middleware once.

**Before ingestion (P1):**

8. Server-side upload allow-list, size cap, magic-byte check, filename normalisation, `created_by` from token.
9. CSRF token or strict `SameSite` + origin check on all form routes.
10. Security headers middleware.
11. Strip `embedding` from every response serializer.
12. Stop returning exception text; log it with a correlation id instead.

**Before LLM features (P2):**

13. Tool allow-list, per-role and per-tenant, with server-side argument validation; `tenant_id` never model-supplied.
14. Approval gate enforced in the dispatcher, not in the prompt.
15. Citation binding to chunk ids; refusal on low confidence.
16. Prompt-injection regression corpus in the test suite.

**Before production claims (P3):**

17. RLS policies plus a non-owner application role; `SET LOCAL app.tenant_id` per transaction.
18. Login throttling and lockout backed by Redis.
19. Revocation store with `jti` + `token_version`; logout endpoint.
20. Structured security logging with tenant and actor ids.
21. Vendored frontend assets or an explicit, documented egress requirement.
22. Unpublish Postgres, Redis, Ollama and pgAdmin from the host network; remove default pgAdmin credentials.

---

## 9. Reproducing this report

```bash
# Runtime behaviour (19 probes, 15 failing)
python3 scripts/audit/phase1_probe.py

# Verify the negatives
grep -rn "|safe" templates/                     # expect no matches
python3 -c "from sqlalchemy.dialects import postgresql; print(hasattr(postgresql,'VECTOR'))"  # False

# Confirm unauthenticated access
python3 - <<'PY'
import asyncio, httpx
from httpx import ASGITransport
from app.main import app
async def main():
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/v1/customers", params={"tenant_id": "00000000-0000-0000-0000-000000000001"})
        print(r.status_code, r.text[:120])
asyncio.run(main())
PY
```

All probe outputs are stored in `scripts/audit/evidence/phase1_runtime_probe.json` with a UTC timestamp.

## Re-check 2026-11-27 — approval binding and the browser surface

### Resolved

| Finding | Evidence |
| --- | --- |
| The HTML routes were unauthenticated and used a hardcoded tenant. | `app/web.py` resolves identity from a signed HttpOnly cookie and takes the tenant from the principal; `tests/test_web.py` proves a second tenant is invisible. |
| No CSRF protection on any state-changing request. | Double-submit token compared with `hmac.compare_digest`; every POST depends on `require_csrf`; missing or mismatched tokens are 403 before the handler (`tests/test_web.py`). |
| An approval could not be tied to the action it authorised. | `action_fingerprint` over the canonicalised payload, re-derived at execution; a changed or tampered payload is refused (`tests/test_approvals.py`). |
| Replay of an approved action was possible. | `executed_at` is checked under `SELECT … FOR UPDATE`; the second execution is 409 and no second row is written. |
| A write tool could be dispatched by the model. | `dispatch_tool` refuses every `requires_approval` tool even if `enabled` is true; only `execute_approved` runs it. |
| An expired or denied approval could still execute. | Expiry is checked at decision and execution; pending, rejected, cancelled and expired states all refuse before any handler runs. |
| A requester could approve their own request. | Refused at decision and re-checked at execution; the approver's `approval:decide` permission is re-read from the database at execution time. |

- **Security headers** — `app/main.py` now sets `X-Content-Type-Options`,
  `X-Frame-Options`, `Referrer-Policy` and a CSP restricted to the two CDNs the
  templates use, with `frame-ancestors 'none'`. Tested in `tests/test_web.py`.
- **CORS** — the wildcard is gone; the allowlist is
  `settings.BACKEND_CORS_ORIGINS`, and the settings validator rejects `*` in
  production. Tested: an unknown origin gets no
  `Access-Control-Allow-Origin`.

### Still open (Part C)

- **Rate limiting** — `/auth/token` and `/login` rely on the per-account lockout
  only; there is no per-IP limit. An in-process limiter would be misleading
  behind more than one worker, so it is left for a shared store.
- **Prompt injection** — covered at the answerability level (the gate refuses
  when evidence is absent and the model cannot override a refusal), and the
  safety set contains injection cases, but there is no dedicated adversarial
  corpus run at the answer level.

---

## Phase 3E (2026-11-28) — additive hardening (see docs/SECURITY_HARDENING.md)

- **S-10 CORS**: registered once; explicit allowlist; `*`+credentials rejected; narrow methods/headers; production guardrail. Fixed.
- **S-14 error disclosure**: `/health/database` + `/health/redis` no longer return `str(e)`; opaque auth errors. Fixed.
- **S-15 headers**: added `Permissions-Policy`, `Strict-Transport-Security` (https+prod only), tightened `Content-Security-Policy` (`object-src 'none'`, no external CDN, no `unsafe-eval`), existing `nosniff`/`DENY`/`no-referrer`. Applied once. `unsafe-inline` remains (documented). Fixed/partial.
- **CDN supply chain**: `unpkg.com`/`cdn.jsdelivr.net` removed; self-hosted pinned HTMX 1.9.6 + Bootstrap 5.3.2 + Bootstrap Icons; CSP updated. Fixed.
- **Structured security logging**: added `app.core.logging` (JSON + redaction) + `app.core.security_events`; **not** previously present; not a rebuild; no secrets/PII in logs; events wired. Added.
- **OpenAPI/docs exposure**: disabled `openapi_url`/`docs_url`/`redoc_url` in production. Fixed.
- **Health exposure**: `/health` minimal; no internals; no metrics endpoint; `/health*` proxy restriction recommended. Partial.
- **Request size**: `MAX_REQUEST_BYTES` middleware + upload `MAX_UPLOAD_BYTES`. Added.
- **Credential hygiene**: placeholders (`postgres:postgres`,`pg`,`change-this-in-production`,`ecc_secure_password`,`admin`,`THROTTLE_ACCOUNT_KEY_SECRET=`,generic-api-key false-positive) documented; `backend/.env.example`/`.env.example`/compose sanitised; `.gitignore`; **no real credential found; history not rewritten.**
- **PM2**: NOT APPLICABLE / not evidenced. **No production-readiness claim.** Phase 3A/3B/3C preserved; RLS + token lifecycle not weakened.

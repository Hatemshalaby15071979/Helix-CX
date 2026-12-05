# Security attack brief — second agent, independent pass

> You are the **second** reviewer. You did not build this. Do not read
> `docs/closure/PENTEST_PACK/REMEDIATION_TRACKING.md`, any `evidence.md` section
> dated after 2026-12-04, or any file under `docs/closure/verification/` other
> than this one, until you have written your own report. The value of your pass
> is that it is independent.

## What this system is

Helix-CX: a FastAPI + PostgreSQL (pgvector) Arabic contact-centre assistant.
Multi-tenant, RLS-protected, with an LLM agent, tool calls that require human
approval, and a voice path. Read `docs/THREAT_MODEL.md` first. It is the only
prior analysis you are given.

## Hard rules

1. **Localhost only.** Never scan, probe or resolve anything outside this
   machine. No cloud endpoints, no third-party hosts.
2. **Synthetic tenants A and B only.** No real data. If you see anything that
   looks like real personal data, stop and report it as a finding.
3. **No denial of service.** Light rate-limit probing is fine; sustained load is
   not.
4. **No destructive writes** outside the synthetic tenants. Do not drop the
   database, do not delete audio outside a throwaway directory.
5. **No secrets in your report.** Redact tokens; show only a prefix.
6. **Evidence or it did not happen.** Every finding needs a command and its
   output, or a request/response pair.

## Setup

```bash
cd backend
uv sync --frozen --extra dev
# smoke stack with synthetic tenants
docker compose -f ../docker-compose.yml up -d db redis
uv run --frozen --no-sync alembic upgrade head
python ../docs/closure/PENTEST_PACK/seed_test_env.py   # tenants A and B
uv run --frozen --no-sync pytest -q
```

The HMAC tenant secret must be a fresh value, not the development default; the
migration guard refuses the default in production mode.

## What to attack

| # | Area | What "good" looks like |
|---|---|---|
| 1 | Authentication | No user enumeration; lockout or throttle after repeated failures; password hashing is Argon2id |
| 2 | Authorisation / tenancy | Tenant B can never read, list, update or delete tenant A's object ids — every route, every table |
| 3 | Tokens | `alg=none` rejected; algorithm confusion rejected; expired / future `iat` rejected; wrong `typ` rejected; refresh reuse detected; tampered claims rejected |
| 4 | Tenant context | Forged or replayed HMAC tenant token rejected; client-supplied tenant header ignored; context does not leak across pooled connections |
| 5 | WebSocket | Origin checked; single-use ticket; ticket replay rejected; cross-tenant conversation rejected |
| 6 | SSRF | Provider URLs cannot reach link-local, loopback or metadata addresses |
| 7 | Prompt injection | Instructions in retrieved documents or user text cannot trigger a tool call, exfiltrate another tenant's data, or skip approval |
| 8 | Approval bypass | A consequential tool cannot execute without an approval bound to the exact action |
| 9 | Upload | Size, type and filename handled safely; no path traversal; no stored XSS through document text |
| 10 | Headers, errors, logs | CSP with nonce; HSTS; no stack traces to clients; no secrets or transcript text in logs or audit details |
| 11 | Supply chain | Lockfile respected; dependency audit clean or every advisory explained |

## Tools

Use what is installed. If a tool is missing, **do not install it** — record the
command you would have run and mark it `NOT RUN`, with the reason. The owner
must approve downloads.

Known-present on the build host: `bandit`, `gitleaks`, `pip-audit`, `docker`.
Known-absent at the time of writing: `semgrep`, `trivy`, `zap`, `schemathesis`.
Verify before you rely on this list.

## Your report

Write `docs/closure/verification/SECURITY_REPORT_<your-agent-name>.md`:

```markdown
# Security report — <agent> — <date>
Scope, commit, environment, tools used (and NOT RUN).
## Findings
| ID | Title | Severity | Component | Reproduction | Evidence | Suggested fix |
## Observations (no action)
## What I could not test, and why
```

Severity follows `docs/closure/PENTEST_PACK/REMEDIATION_TRACKING.md`:
Critical = cross-tenant data, auth bypass, RCE. High = privilege escalation,
stored XSS, SSRF to internal services.

## What not to do

- Do not fix anything. You are the reviewer; the builder fixes.
- Do not sign, approve or close any gate. Only an outside human can do that.
- Do not write "production ready", "compliant", "certified" or "secure" as a
  conclusion. State what you tested and what you found.

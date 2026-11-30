# Phase 9 — Deployment Preflight Record

This is a verifiable preflight procedure, not authorization to deploy. Evidence
columns refer to tests executed in this environment on 2026-11-30.

| Check | Required condition | Evidence | Result |
|---|---|---|---|
| Configuration | Complete production config; no placeholders; guardrails enforced | `tests/test_phase8_operations.py::test_production_config_rejects_unsafe_values`, `test_login_sets_secure_cookie_attributes` | PASS |
| Database | Accessible, migrated, RLS + verifier ownership correct | `tests/test_phase9_infra.py::test_pg_migrations_rls_and_verifier` (head `f2a3b4c5d6e7`), `test_pg_transaction_integrity_and_reconnect` | PASS (isolated PG) |
| Redis | Accessible; failure classified; reconnect works | `tests/test_phase9_infra.py::test_real_redis_connectivity_and_failure_classification` with real Redis container | PASS |
| Security | Secure cookies, CSRF, XSS escaping, tenant isolation, secret redaction | `tests/test_phase7_security.py`, `tests/test_frontend.py`, `test_phase8_operations.py` | PASS |
| TLS/proxy | HTTPS termination, trusted proxy, CORS origins reviewed | `docs/PHASE_8_OPERATIONS_RUNBOOK.md` §6; production config guardrails require HTTPS provider URLs | PARTIAL (no real proxy deployed here) |
| WebSocket | Valid ticket connection, invalid Origin rejection, replay/expiry, retry logic | `tests/test_phase7_security.py`, `tests/test_frontend.py`, `tests/test_voice_api.py`; `helix.js` bounded reconnection | PASS |
| Health checks | Liveness/database/redis endpoints operational and redacted | `tests/test_phase9_infra.py::test_health_endpoints_against_real_pg`, `test_phase8_operations.py::test_health_endpoints` | PASS |
| Backup | Procedure documented; restore rehearsal not executed | `docs/PHASE_8_OPERATIONS_RUNBOOK.md` §11 | PARTIAL |
| Provider | Configured provider reachable OR explicitly disabled | Real Ollama evaluation (`evaluation/real_provider/real_provider_report.json`); STT/TTS remain disabled | PARTIAL (LLM/embeddings PASS; STT/TTS BLOCKED) |
| Accessibility | Automated + keyboard PASS; manual screen-reader checklist pending | `test_phase8_accessibility.py`, axe evidence, AT-SPI evidence, `PHASE_9_SCREEN_READER_CHECKLIST.md` | PARTIAL |

## Operator actions before controlled deployment review
1. Provision real secrets (SECRET_KEY, HMAC secret, throttle secret) in secret manager.
2. Apply migrations with admin credential; verify head `f2a3b4c5d6e7`.
3. Provision runtime roles; verify NOSUPERUSER/NOBYPASSRLS and RLS policies, including outbox.
4. Configure dispatcher with dedicated outbox role or per-claim tenant context (see runbook).
5. Configure TLS proxy, trusted proxy IPs, CORS/WS origins.
6. Configure STT/TTS providers and data policy OR keep voice disabled.
7. Import Grafana dashboard/alerts and verify monitoring.
8. Rehearse backup/restore in an isolated environment.
9. Complete manual screen-reader checklist.
10. Re-run full regression against the exact deployable build.

## Decision rule
Documentation completeness alone does not qualify a deployment. Actual operator
evidence for items 1–10 is required before a controlled deployment authorization review.

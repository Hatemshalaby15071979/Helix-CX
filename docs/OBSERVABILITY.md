# Observability & Resilience — Phase 3F

**Local integration verification; not production deployment.** No external
collector or production Redis is claimed operational.

## A. Prometheus metrics

`app/observability/metrics.py` with a dedicated `CollectorRegistry`. Single HTTP
middleware (`observability_and_rate_limit`) instruments requests. `/metrics`
(GET, excluded from OpenAPI).

- HTTP: `http_requests_total{method,route_class,status_class}`,
  `http_request_duration_seconds{method,route_class}`, `http_request_failures_total`.
- DB: `db_operation_duration_seconds`, `db_connection_errors_total`, `db_pool_utilization`.
- Redis: `redis_connection_failures_total`, `rate_limit_events_total`,
  `login_throttle_events_total`.
- Resilience: `circuit_breaker_state{provider}` (0/1/2),
  `circuit_breaker_transitions_total`, `circuit_breaker_rejections_total`.
- App: `background_tasks_total`, `external_provider_duration_seconds`,
  `external_provider_errors_total`, `embedding_duration_seconds`,
  `retrieval_duration_seconds`.

**Cardinality control:** labels are method / coarse route class / status class /
provider / operation / scope / decision. **No user IDs, emails, tokens, request
IDs, tenant IDs, IPs or raw paths.** `route_class()` maps to ≤19-char classes.

**Endpoint protection:** `METRICS_ENABLED` (default true), `METRICS_REQUIRE_AUTH`
(default true) with `X-Metrics-Token` constant-time comparison; no token ⇒ 404.
**Recommended deployment control: reverse-proxy internal-network restriction**
(`ops/reverse-proxy/*.example`); metrics endpoint must not be public.

## B. Distributed API rate limiting

`app/services/api_rate_limit.py`, **separate** from Phase 3B login throttling,
which remains independent (`/api/v1/auth/token` and `/login` **excluded** from
the general limiter to avoid double charging). Redis-backed **Lua** atomic
`INCR`+`EXPIRE` (window bucket key includes `int(time.time())//window`), shared
via the single `throttling._get_redis_client()` source. Scopes: `ip`, `user`,
`tenant` (user/tenant from verified access-token claims). Identity is
SHA-256-pseudonymised before Redis key use. Per-IP/user/tenant RPM, `429` +
`Retry-After` + `X-RateLimit-{Limit,Remaining,Reset}`. Policy table by route
(auth 60, search 60, knowledge 120, approvals 120, API 300 rpm).

**Trusted proxy:** `TRUSTED_PROXY_IPS`; untrusted `X-Forwarded-For` ignored.
**Failure policy:** `API_RATE_LIMIT_FAILURE_POLICY=fail_closed` default
(503 generic `"Rate limiting temporarily unavailable"`); `fail_open` allowed
explicitly. **No process-local fallback.** Disabled by default
(`API_RATE_LIMIT_ENABLED=false`) for dev; **enabled in `docker-compose.prod.yml`**.

## C. Circuit breakers & retries

`app/resilience/circuit_breaker.py`: CLOSED→OPEN→HALF_OPEN, asyncio.Lock,
failure threshold, recovery timeout, limited half-open probes, reset on
success, structured logs + Prometheus state metrics. `app/resilience/retry.py`:
bounded exponential backoff + jitter; **non-idempotent calls never retried**.
Wrapped external calls: Ollama embeddings (`embed`) and chat (`generate`),
with provider latency/error metrics; embedding and retrieval histograms.
**No circuit breaker around local DB operations.** Provider failures are raised
as typed errors (not empty successes); graceful degradation is NOT enabled by
default and must be decided per operation.

## D. OpenTelemetry tracing

`app/observability/tracing.py`: official OTel SDK + FastAPI/SQLAlchemy/Redis/
HTTPX instrumentation, W3C Trace Context, per-request `X-Request-ID` preserved.
Config: `OTEL_ENABLED` (default false), `OTEL_SERVICE_NAME`, `OTLP_ENDPOINT`
(no hardcoded collector), `OTEL_EXPORTER_OTLP_PROTOCOL`, `OTEL_TRACES_SAMPLER`,
`OTEL_TRACES_SAMPLER_ARG`, `OTEL_EXPORT_TIMEOUT_MS`,
`OTEL_EXPORTER_OTLP_HEADERS` (treated as secret, never logged). Disabled mode
installs no provider. **Collector test used a local fake OTLP collector
(`tests/test_phase3f_otel_collector.py`) — no external collector verified.**
No secrets/PII/raw bodies added as span attributes; SQL instrumentation does
not record parameter values by default.

## E. CSP nonce

See `docs/CSP_NONCE_BROWSER_TEST.md`. `unsafe-inline` removed from script-src
and style-src; per-response nonce; `CSP_REPORT_ONLY` available.

## F. Bundled monitoring assets

Provided as templates, not as a running stack:

- `backend/ops/monitoring/alerts-multi-agent.yml` — Prometheus alert rules.
- `backend/ops/monitoring/grafana-multi-agent-dashboard.json` — agent/API dashboard.
- `backend/ops/monitoring/grafana-voice-dashboard.json` — voice-session dashboard.

They are inert files until an operator loads them into a Prometheus/Grafana
instance; nothing here claims a deployed collector.

## Tests / status
`tests/test_phase3f_observability.py` (10), `test_phase3f_rate_limit.py` (9,
real Redis at 127.0.0.1:6380), `test_phase3f_resilience.py` (9),
`test_phase3f_otel_collector.py` (2), `test_phase3f_csp.py` (6). PostgreSQL
545 passed/0 skipped; SQLite 488 passed/40 skipped. Real Chromium nonce test: 0
CSP violations, HTMX swap works, CSRF preserved, unauthorized script blocked.
**Not production deployment.**

# HTTPS & Reverse Proxy Hardening

Phase 3E.1. **No verified production reverse proxy exists in this repository.**
`ops/reverse-proxy/nginx.conf.example` + `ops/reverse-proxy/Caddyfile.example`
are **examples**, not deployed configs; no real domains. **External reverse
proxy IS required for production** (HTTPS termination, etc.); app binds
`127.0.0.1:8000` in `docker-compose.prod.yml`. Not claiming live verification.

## Requirements

- **HTTPS termination** at proxy; valid certs; TLS1.2/1.3.
- **HTTP→HTTPS redirect.**
- **Correct forwarded-protocol handling**: proxy sets `X-Forwarded-Proto=https`; app emits **HSTS only** for secure https + production; `Strict-Transport-Security max-age=31536000; includeSubDomains`.
- **Trusted proxy**: `TRUSTED_PROXY_IPS` (comma-separated IPs/CIDRs) for `X-Forwarded-For` resolution (`app.services.throttling.resolve_client_ip`); restrict proxy IPs; empty disables header trust. `real_ip_header` + `set_real_ip_from`.
- **Security headers**: app sets `X-Content-Type-Options`,`X-Frame-Options DENY`,`Referrer-Policy`,`Permissions-Policy`,`CSP`,`HSTS`. Proxy should not duplicate/conflict.
- **Request-size limits**: proxy `client_max_body_size` + app `MAX_REQUEST_BYTES` + `MAX_UPLOAD_BYTES`.
- **Timeouts**: `client_body_timeout`,`client_header_timeout`,`proxy_connect_timeout`,`proxy_read_timeout`,`proxy_send_timeout`,`send_timeout`.
- **Restricted operational endpoints**: `/api/v1/health`,`/api/v1/health/database`,`/api/v1/health/redis` sanitized + **restrict to internal/trusted** (don't expose detailed state publicly); **no `/metrics` in app (Phase 3F); if added restrict**; OpenAPI/docs disabled production. **Liveness/readiness remain operational** (`/api/v1/health` 200 `status`; `health/database`,`health/redis` sanitized; no raw error).

## App integration

`settings.is_production`, `secure_request=scheme https or X-Forwarded-Proto https`, `TRUSTED_PROXY_IPS`. No invented domain. App not claiming proxy deployed. `MAX_REQUEST_BYTES`.

## Not in scope (Phase 3F)

No Prometheus `/metrics`; no distributed rate limiting; no distributed tracing in app.

# Provider egress design and operator firewall rules (F2)

Status: **engineering design, not a live deployment**. Verified by compose config and the smoke-stack connectivity step in CI; no production firewall has been configured or tested here.

## Topology

| Network | `internal` | Attached services | Purpose |
| --- | --- | --- | --- |
| `ecc-network` | `true` | `db`, `redis`, `api`, `retention`, optional in-compose `ollama` | Data plane. No route to external networks. |
| `ecc-egress` | `false` | **`api` only** | Sole route to on-premises speech and Ollama providers. |

`db`, `redis`, `retention` and the optional in-compose `ollama` are deliberately never attached to `ecc-egress`. Retention talks only to Postgres and Redis; it has no provider dependency. The API is published on `127.0.0.1:8000` only and is expected to sit behind a reverse proxy.

## Configuration (no secrets in these variables)

In `docker-compose.prod.yml` the API service reads:

- `OLLAMA_BASE_URL` — default `http://ollama:11434` for the in-compose provider; set to the on-premises host when using external Ollama.
- `VOICE_STT_URL`, `VOICE_TTS_URL` — on-premises OpenAI-compatible speech endpoints (HTTPS required by application validation).
- `HOST_GATEWAY_IP` — value for `host.docker.internal` in `extra_hosts` (default `host-gateway`).
- `ONPREM_SPEECH_HOSTNAME` / `ONPREM_SPEECH_HOST_IP`, `ONPREM_OLLAMA_HOSTNAME` / `ONPREM_OLLAMA_HOST_IP` — additional `extra_hosts` entries for host-network services. Defaults are inert labels, not credentials.

Use fixed IPs or an internal DNS resolver you control; do not point these at the public internet.

## Firewall rules operators must apply

These are rules for the **host and upstream network**, not things compose enforces by itself. `ecc-network` being `internal: true` blocks routing out of that bridge; the host firewall still governs the `ecc-egress` bridge.

1. **Default deny outbound** for containers attached to `ecc-egress`, then allow only:
   - `api` → on-premises STT/TTS host, TCP port of the speech service (e.g. 8443/443).
   - `api` → on-premises Ollama host, TCP 11434 (or the configured port).
   - `api` → your internal DNS resolver and, if required, your internal NTP/OTLP collector.
2. **Deny all outbound** from `db`, `redis`, `retention` and in-compose `ollama`. They have no egress interface; also enforce this in the host firewall so a future compose mistake cannot silently open a route.
3. **Deny api → internet** (no general web egress, no package registries at runtime). Model downloads and image pulls happen outside the runtime network path.
4. **Inbound**: only the reverse proxy may reach `api` on loopback:8000. No host port for `db`, `redis`, `ollama` or the egress bridge.
5. **TLS and identity**: speech/Ollama endpoints must present certificates from your internal CA; mount that CA into the API container. No credential is stored in this repository.
6. **Logging**: log denied egress attempts to the operator SIEM. Alert on any egress attempt from a non-api container.

## Evidence / how to verify

```sh
cd backend
env POSTGRES_USER=stub POSTGRES_PASSWORD=stub POSTGRES_DB=stub \
  DATABASE_URL='postgresql+asyncpg://stub:stub@db:5432/stub' \
  SECRET_KEY=stub-thirty-two-characters-minimum \
  THROTTLE_ACCOUNT_KEY_SECRET=stub-thirty-two-characters-minimum \
  TENANT_CONTEXT_HMAC_SECRET=stub REDIS_URL='redis://:stub@redis:6379/0' \
  REDIS_PASSWORD=stub METRICS_AUTH_TOKEN=stub \
  BACKEND_CORS_ORIGINS='["https://example.invalid"]' \
  docker compose -f docker-compose.prod.yml config --format json
```

`pytest backend/tests/test_compose_network_egress.py` asserts the network memberships and provider-address configurability. The CI smoke job step **Assert egress network isolation (F2)** runs a real connectivity check: `api` reaches a stub on `ecc-egress`, `retention` does not. Both are test doubles; neither is an independent security assessment.

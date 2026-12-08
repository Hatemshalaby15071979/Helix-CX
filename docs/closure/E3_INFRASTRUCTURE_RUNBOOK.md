# E3 Infrastructure Runbook (reviewed, on-premises)

**Gate:** E3 — production infrastructure, TLS, secrets, monitoring, retention.
**Owner:** Infrastructure/operator, with security and service owners.
**Status:** PENDING — technical procedure only. The gate closes only when an
authorized operator signs the approval register with all criteria PASS.

This is the reviewed consolidation of the untracked
`docs/E3_INFRASTRUCTURE_RUNBOOK.md` (left in place, unmodified) and the E3
section of `docs/closure/R6_EXTERNAL_GATE_RUNBOOKS.md`. It assumes an
**on-premises or privately hosted** deployment. **No cloud service is assumed:**
there is no cloud secret manager, no managed database, no hosted log sink and no
external certificate authority unless the operator explicitly chooses one.

**Rules that apply to every step:**
- Never put a secret value in a command argument, shell history, log, ticket or
  screenshot. Use files with `0600`, an OS keyring, `systemd` credentials, or the
  operator's secret store; pass secret **references**, not values.
- Never reproduce the public development tenant HMAC key anywhere. Treat any
  database that ever held it as compromised (G15).
- Do not hard-code the migration revision. Read it from `alembic heads`.

---

## 1. On-premises topology

```
[clients] --HTTPS--> [reverse proxy / TLS termination] --HTTP(localhost)--> [api]
                                                        \--> [retention worker]
[api] --private network--> [PostgreSQL 16 + pgvector] [Redis]
[api] --HTTPS--> [speech provider host]   (only if VOICE_ENABLED)
[api] --OTLP/HTTP--> [monitoring collector] (only if OTEL_ENABLED)
```

- All components on a private network; only the reverse proxy is reachable by
  clients. Database, Redis, metrics and the app's loopback port are not exposed.
- The voice provider host, when used, is reachable only from the app host on the
  provider port and only after the firewall rules in §7.
- No service requires internet access at runtime. Installation-time downloads
  (container images, model weights) are a separate, approved maintenance step.

**Verifiable before provisioning (already evidenced):** Python 3.11 container;
PostgreSQL 16 + pgvector compatibility; a single linear migration chain; runtime
role least privilege and RLS attack tests; production config guardrails; frozen
`uv.lock`; non-root image; monitoring artifacts present.

### 1.1 Topology limits (single node) and the pilot tier

The production compose is deliberately **single-node**. It runs exactly one of
each stateful/stateless service:

- one `api` container (multiple uvicorn workers, but one host),
- one PostgreSQL 16 + pgvector instance (single primary, no replica),
- one Redis 7 instance (AOF persistence, password-authenticated),
- one `retention` worker in loop mode (advisory-locked),
- one reverse proxy terminating TLS.

These are limits, stated so they are not mistaken for guarantees:

- **No HA.** A host, database, Redis or proxy failure is an outage. There is no
  failover, no replica promotion, and no leader election beyond the retention
  advisory lock.
- **Redis is authenticated and internal-only, but not TLS.** `redis-server`
  runs with `--requirepass`; it publishes no host port and sits on
  `ecc-network`, which is declared `internal: true`. Traffic between `api` /
  `retention` and `redis` crosses the Docker bridge in plaintext. On a single
  host with an internal bridge and a strong password the exposure is the host
  itself — not zero, but bounded. See §1.3 for the TLS evaluation.
- **One retention worker.** `restart: unless-stopped` restarts it after a crash;
  the heartbeat healthcheck surfaces a stall. A second worker would be safe (the
  advisory lock serialises runs) but none is provisioned.
- **RPO/RTO are not yet defined.** They are an owner decision proven in E4 (see
  §10 and §1.2). Until then backup cadence and restore time are unapproved, not
  zero.
- **No cross-host replication, quorum or split-brain handling.** Scaling beyond
  one host requires one of the options in §1.2.

**Pilot tier (owner-provided).** The pilot host is a single development/pilot
machine: MSI MS-7D08, Intel i7-10700, 16 GiB RAM, AMD RX 6700 XT 12 GB,
Ubuntu 26.04 / kernel 7.0. Pilot concurrency target is **8** (the evaluation
harness tests 1/2/4/8/12). This tier is explicitly **not** a production HA tier;
it is sized for evaluation and a small pilot and has no redundancy.

### 1.2 HA options and RPO/RTO (options only — NOT built)

**Decision: HA is not built in this repository.** The options below are recorded
so the owner's choice is explicit rather than implicit. Choosing one is a new
infrastructure project, not a configuration change.

| Concern | Option A — pilot (current) | Option B — warm standby | Option C — managed/HA |
|---|---|---|---|
| PostgreSQL | single primary, dump backups | streaming replica + promotion (Patroni/repmgr) | managed multi-AZ (only if the no-cloud constraint is relaxed) |
| Redis | single instance, AOF | Redis Sentinel (3 nodes) or Cluster | managed Redis with replication |
| API | one host, N workers | 2+ hosts behind the proxy, shared DB/Redis | autoscaled behind a load balancer |
| Proxy | single instance | 2 proxies + VIP/keepalived | managed load balancer |
| Retention | one loop worker (advisory lock) | same worker on each host; the lock makes it safe | same |
| RPO | = last successful backup (cadence to be approved) | seconds–minutes (replica lag) | provider-defined |
| RTO | = restore time (measure in E4) | minutes (promotion) | provider SLA |

- Option B is a separate project: replica provisioning, failover automation,
  split-brain guards, monitoring, and an E4 failover/restore rehearsal.
- Option C is listed only if the owner relaxes the on-premises/no-cloud
  assumption stated at the top of this runbook.
- **RPO/RTO must be chosen by the owner** and then proven in E4. Until then they
  are **UNKNOWN**, never "zero".

### 1.3 Redis transport security (evaluated, not changed in R10)

Current production compose: `redis-server --requirepass ${REDIS_PASSWORD} …`, no
published host port, on `ecc-network` (`internal: true`). The **authenticated
internal-only** posture is therefore already implemented. The open question is
TLS on the wire.

| Option | Effort | Residual risk / notes |
|---|---|---|
| Keep authenticated internal-only (status quo) | none | plaintext on the host bridge; any host process that can reach the bridge and knows the password can read/write. Acceptable for a single-host pilot; not for multi-host or an untrusted network. |
| Redis TLS (`--tls-port`, `--tls-cert-file`, `--tls-key-file`, `--tls-ca-cert-file`) | moderate | generate/rotate certs (internal CA); switch `REDIS_URL` from `redis://` to `rediss://`; update the healthcheck to `redis-cli --tls`; add a test. Code + config change requiring a change record and a test update. |
| Redis on a unix socket / loopback only | low–moderate | removes the network path but changes the compose topology and the client URL. Not chosen. |

**Recommendation:** for the pilot tier, the authenticated internal-only Redis is
sufficient and is what ships. For any **multi-host or shared-network**
deployment, enable Redis TLS (or a managed Redis with TLS) as part of E3 before
sign-off. No Redis change is made in R10.

---

## 2. Secrets — on-premises storage without a cloud secret manager

| Secret | Generate (do not echo) | Storage |
|---|---|---|
| `SECRET_KEY` | `openssl rand -base64 48 > /secure/path/secret_key` | `0600` file owned by the service account, or `systemd` `LoadCredential=` |
| `TENANT_CONTEXT_HMAC_SECRET` | `openssl rand -hex 32 > /secure/path/tenant_hmac` | same; never printed; never in compose |
| `THROTTLE_ACCOUNT_KEY_SECRET` | `openssl rand -base64 48 > /secure/path/throttle` | same |
| DB admin DSN | operator-provisioned | migrator-only credential file, `0600` |
| DB runtime DSN | operator-provisioned | runtime credential file, `0600` |
| `REDIS_URL` / Redis password | operator-provisioned | runtime credential file, `0600` |
| `METRICS_AUTH_TOKEN` | `openssl rand -hex 32 > /secure/path/metrics_token` | proxy/service credential file, `0600` |
| `VOICE_PROVIDER_API_KEY` | provider-issued | credential file, `0600`; only if `VOICE_ENABLED` |

- Preferred on-prem mechanisms: OS keyring, `systemd` `LoadCredential=` /
  `EnvironmentFile=` pointing at a `0600` root-owned file, or an existing
  enterprise vault appliance. If none exists, an encrypted file on a restricted
  volume is the minimum.
- Generate with a redirect to a file (as above), never `export SECRET=$(...)`
  followed by a command that could log it.
- Rotation: see `docs/PHASE_8_OPERATIONS_RUNBOOK.md` §12. HMAC rotation requires
  a coordinated verifier update and app restart; existing tenant tokens are
  invalidated and must be re-minted.

---

## 3. TLS termination and certificates (internal CA or public CA)

- Terminate TLS at the reverse proxy (nginx/Traefik/Caddy/Envoy). The app listens
  on loopback only; the proxy is the only public listener.
- Certificate options: a public CA if the host name is public, or an **internal
  CA** if the deployment is private. For an internal CA, distribute the CA root
  to clients and to any service that calls the API.
- Enforce HTTPS; redirect HTTP to HTTPS; set HSTS at the proxy.
- Forward `X-Forwarded-Proto` and `X-Forwarded-For` **only** from the proxy, and
  set `TRUSTED_PROXY_IPS` to the proxy address(es). Do not trust client-supplied
  forwarded headers.
- Set `BACKEND_CORS_ORIGINS` to the exact production origin(s); wildcards are
  rejected in production.
- WebSocket: forward `Upgrade`/`Connection`; validate `Origin` against
  `BACKEND_CORS_ORIGINS`; voice tickets are short-lived and single-use.
- Protect `/metrics` (`METRICS_REQUIRE_AUTH=true`, token via credential file).

---

## 4. Time synchronisation

- Run `chrony`/`ntpd` against an internal time source (or approved external
  source) on the DB, Redis, app, proxy and voice hosts.
- Verify with `chronyc tracking` / `timedatectl`; clock skew breaks JWT expiry,
  approval expiry, retention windows and audit ordering.
- Record the time source in the deployment change record.

---

## 5. Database provisioning and migration (dynamic head)

```bash
# 1. Roles (least privilege)
CREATE ROLE helix_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS NOREPLICATION;
-- separate migration/admin role with the DDL privileges alembic needs
#
# R14-B runbook-gap fix — how the app logs in: `helix_runtime` is NOLOGIN, so
# the app can never connect AS it directly. Provision a login role that
# assumes it via the role GUC default (literal SQL; password from the
# operator secret store, never argv/history/company docs):
#   CREATE ROLE helix_app LOGIN PASSWORD '<from secret store>'
#     NOSUPERUSER NOBYPASSRLS NOREPLICATION;
#   GRANT helix_runtime TO helix_app;
#   ALTER ROLE helix_app SET role = helix_runtime;
# The app's DATABASE_URL then uses helix_app, and every new session starts
# with current_user = helix_runtime — which is what the production startup
# guard (app/db/runtime_role.py) checks. Do NOT "fix" this by making
# helix_runtime a LOGIN role in production; direct LOGIN is a dev/test
# convenience only (local throwaway databases).

# 2. Apply migrations with the migration credential (from a 0600 file, not argv)
cd backend
set -a; . /secure/path/migration.env; set +a   # contains DATABASE_URL + HMAC secret
alembic upgrade head
alembic heads          # expect exactly ONE head; do not hard-code the id
alembic current        # must equal the single head above
```

- Test the chain on a fresh database **and** as an upgrade from the current
  production head; never edit an applied revision.
- Verify RLS on every tenant table: `relrowsecurity = t` and
  `relforcerowsecurity = t`.
- Verify the runtime role: `rolsuper = f`, `rolbypassrls = f`.
- Verify the tenant-context verifier exists, is owned correctly, is not readable
  by the runtime role, and rejects the public development key.

---

## 6. Health verification

```bash
curl -sf https://cx.example.internal/api/v1/health
curl -sf https://cx.example.internal/api/v1/health/database
curl -sf https://cx.example.internal/api/v1/health/redis
# readiness reflects DB + Redis + provider; 503 when any is down
curl -sf https://cx.example.internal/api/v1/health/ready
# metrics, authenticated, no identity labels
curl -sf -H "X-Metrics-Token: <from-file>" https://cx.example.internal/metrics | head
```

No connection strings, versions or stack traces may leak in responses.

---

## 7. Firewall rules (including the voice host)

Default deny inbound; allow only:

| From | To | Port | Purpose |
|---|---|---|---|
| clients | reverse proxy | 443/tcp | HTTPS |
| reverse proxy | app host (loopback/private) | 8000/tcp | API/WebSocket |
| app host | PostgreSQL | 5432/tcp | DB |
| app host | Redis | 6379/tcp | throttle/rate-limit |
| app host | monitoring collector | OTLP port | traces (if enabled) |
| app host | **voice provider host** | provider port (e.g. 3900/tcp) | STT/TTS (if enabled) |

- The voice host accepts connections **only** from the app host; it is never
  exposed to clients or the internet.
- If VoiceStudio runs in its documented container mode, publish it on loopback
  (`-p 127.0.0.1:3900:3900`) or bind it to the private interface, and firewall it
  to the app host only.
- Egress: default deny except the approved maintenance window for image/model
  downloads. Verify the provider makes no unsolicited outbound connections
  before production (see `docs/closure/E1_VOICESTUDIO_SUITABILITY.md`).

---

## 8. Monitoring import and verification

- Import `backend/ops/monitoring/grafana-multi-agent-dashboard.json`,
  `grafana-voice-dashboard.json`, and `alerts-multi-agent.yml`.
- Verify alert delivery to the on-prem receiver (email/webhook/PagerDuty-style
  endpoint) with a synthetic trigger.
- Alert on: high error rate, DB pool exhaustion, Redis outage, voice provider
  circuit open, retention partial/disabled, readiness failing.

---

## 9. Retention and the G18/G19 owner decisions

- `VOICE_TRANSCRIPT_RETENTION_DAYS` ≥ 1, or `0` only with a non-empty
  `RETENTION_WAIVER_REASON` (logged at startup).
- `CHAT_RETENTION_DAYS` ≥ 1; `OUTBOX_RETENTION_DAYS` ≥ 1.
- The retention worker runs in loop mode with an advisory lock and a heartbeat
  healthcheck; mount the same audio storage root if `VOICE_STORE_AUDIO=true`.
- **G18 (audit horizon/legal hold) — PROVISIONAL (R10-C):** audit details are
  kept **365 days online, then archived; never deleted automatically.** The
  application never deletes `audit_events`; archival is an operator export to
  the approved archive store, and any prune is a separate approved procedure.
  `AUDIT_DETAILS_SCRUB_ENABLED` stays `false` by default and `LEGAL_HOLD=true`
  blocks scrubs. **provisional decision recorded, owner confirmation pending;
  local legal advice required.** This is not owner approval.
- **G19 (log policy) — PROVISIONAL (R10-C):** operator logs are kept **30 days**,
  accessible to **named operators only**, with **redaction on by default**.
  Configure it at the sink, not in the app:
  - systemd-journald: `MaxRetentionSec=30d` (with a matching `SystemMaxUse`);
  - or logrotate: `daily`, `rotate 30`, `maxage 30`, `compress`.
  Restrict read access to a named group/ACL (e.g. a `helix-ops` group) and verify
  with a deletion/expiry test on the real sink. **provisional decision recorded,
  owner confirmation pending; local legal advice required.**
- Unpurged content-bearing columns are recorded in `docs/closure/evidence.md`
  (G22). Do not assume retention removes them.

---

## 10. Backup and E4 dependency

- E3 does not close the recovery gate. **E4** requires a production-equivalent
  restore with owner-approved RPO/RTO (`docs/closure/R6_EXTERNAL_GATE_RUNBOOKS.md`
  E4).
- Backup storage (on-prem): a separate encrypted volume or backup appliance, not
  the database host; access restricted to the backup operator; keys stored
  separately from the backup; retention approved by the service owner.
- Back up PostgreSQL (custom-format dump) and any `VOICE_STORE_AUDIO` volume.
  Test a restore to an isolated target and verify the migration head, policies,
  grants, RLS and representative records.
- Never restore over a live database without an approved, isolated target.

---

## 11. Rollback

```bash
# 1. Remove ingress / stop traffic at the proxy
# 2. Downgrade with the migration credential (from file, not argv)
cd backend
alembic downgrade <target-revision>   # choose from `alembic history`
alembic current
# 3. If any HMAC-related migration was rolled back, rotate the tenant HMAC secret
#    (generate to a file, update the verifier, restart; existing tokens invalid)
# 4. Restart the app; verify health; preserve evidence
```

Do not downgrade or overwrite production data as a routine rollback. Any
database that ever held the public development HMAC key is compromised until
rotation completes (G15).

---

## 12. Argon2id re-benchmark

Defaults: `m=19456 KiB`, `t=6`, `p=1`, bounded in `app/core/config.py`. The
R13-A change raises the time cost from the OWASP minimum of 2; OWASP suggests
tuning to ≥50 ms on the target hardware.

```bash
cd backend
.venv/bin/python - <<'PY'
import statistics, timeit
from app.core.security import get_password_hash, verify_password
from app.core.config import settings
pw = "benchmark-password-only"
h = timeit.repeat(lambda: get_password_hash(pw), number=1, repeat=20)
digest = get_password_hash(pw)
v = timeit.repeat(lambda: verify_password(pw, digest), number=1, repeat=20)
print(f"hash median={statistics.median(h)*1000:.1f}ms")
print(f"verify median={statistics.median(v)*1000:.1f}ms")
print(f"params m={settings.ARGON2_MEMORY_COST_KIB} t={settings.ARGON2_TIME_COST} p={settings.ARGON2_PARALLELISM}")
PY
```

R6 historical measurement (Python 3.11.16, `argon2-cffi` 23.1.0, `t=2`): hash
median **20.3 ms**, verify median **20.0 ms**, below the 50 ms target.

R13-A measured `t=6` at **57.5 ms** median on the development host; R13-V
independently measured **68.2 ms** (20 hashes) on that host. Both clear the
numeric threshold locally. The pilot host has not been measured, so this is not
a production-hardware PASS; re-benchmark there and keep E3 OPEN until its
provisioned criteria are accepted. Rollback note: keep verify-both (Argon2 +
legacy bcrypt) for at least one release.

---

## 13. Voice provider configuration (only if `VOICE_ENABLED=true`)

- `VOICE_STT_PROVIDER` / `VOICE_TTS_PROVIDER` must be `openai` or `http`.
- `VOICE_STT_URL` / `VOICE_TTS_URL` must be HTTPS in production.
- `VOICE_PROVIDER_API_KEY` must be non-empty and non-placeholder for `openai`.
- `VOICE_DATA_REGION` and `VOICE_PROVIDER_RETENTION_POLICY` must be declared.
- `VOICE_STORE_AUDIO` stays `false` unless an absolute `VOICE_AUDIO_STORAGE_DIR`
  is set and privacy sign-off is obtained.
- Provider health is probed at startup; failure is fail-closed. E1 remains NOT
  PASSED until a live acceptance run and owner sign-off exist.

---

## 14. Deployment change record

Record outside the repository: date, operator, commit SHA, tag, host/OS, DB and
pgvector versions, Redis version, image digest, secrets rotated (Y/N, no values),
Argon2 parameters and measured hash/verify times, migration before/after
(`alembic current`), RLS/runtime-role verification, health results, monitoring
import/alert test, backup location and last restore rehearsal, rollback rehearsal,
and infrastructure/service owner sign-off.

---

## 15. Evidence capture and pass/fail

Capture: provisioned environment; secret-store references (no values); certificate
issuer/expiry/SANs (no private key); sanitized proxy config; `alembic upgrade`
log and `alembic current`; RLS and role queries; health responses; dashboard/alert
evidence; Argon2 output; rollback rehearsal; completed change record; GitHub
hardening checklist (manual, owner).

| Criterion | Pass condition |
|---|---|
| Environment | isolated, private, non-root runtime |
| Secrets | none in repo/image/compose/shell history; references only |
| TLS | valid chain, HTTPS only, trusted proxy |
| Migration | `alembic current` equals the single `alembic heads` output |
| RLS | all tenant tables `relrowsecurity=t`, `relforcerowsecurity=t` |
| Runtime role | `rolsuper=f`, `rolbypassrls=f` |
| Health | live/ready/db/redis healthy; no internal leakage |
| Monitoring | all artifacts imported; alert receipt verified |
| Retention | values or waiver recorded; G18/G19 decisions recorded |
| Backup | location, encryption, access recorded; E4 restore separate |
| Argon2 | ≥50 ms on production hardware, or documented accepted deviation |
| Rollback | downgrade + HMAC rotation + health rehearsed |

**E3 closes only when an authorized operator signs the approval register with
every criterion PASS. This document does not close E3.**

---

## 16. References

- `docs/closure/R6_EXTERNAL_GATE_RUNBOOKS.md` — E3 summary, E4, G18/G19/G15.
- `docs/PHASE_8_OPERATIONS_RUNBOOK.md` — governing operations and rotation.
- `docs/POSTGRESQL_ROLLBACK_RUNBOOK.md`, `docs/RLS_ROLLBACK.md` — rollback.
- `docs/closure/evidence.md` — R8 fixture/G22 evidence and R6 Argon2 measurement.
- `docs/closure/E1_VOICESTUDIO_SUITABILITY.md` — voice provider suitability.
- `backend/app/core/config.py`, `backend/app/core/security.py` — guardrails.

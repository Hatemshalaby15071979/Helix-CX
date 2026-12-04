# R6 external-gate runbooks (prepare only)

**State:** technical preparation only. E1, E2, E3, E4, audit-retention and deployment authorization remain owner-owned and open. Do not sign the approval register or mark any gate closed from these instructions.

## Common evidence and rollback rules

- Use a change record from `docs/templates/DEPLOYMENT_CHANGE_RECORD.md` for every rehearsal or deployment. Store reports in the approved evidence store; redact credentials, personal data, tokens, and tenant identifiers.
- Record UTC timestamps, software/image digest, commit SHA, operator, approver, exact commands, exit status, and the owner-approved thresholds. Use synthetic data unless an owner-authorized production exercise explicitly requires otherwise.
- Stop on unexplained data loss, cross-tenant visibility, failed health checks, unexpected outbound traffic, missing owner authorization, or an unmet pass criterion. Preserve logs and return traffic to the last known-good deployment. Never restore over a live database during a rehearsal.

## E1 — production-provider voice test and sign-off

**Prerequisites:** named production STT/TTS provider and model; owner-approved test corpus and thresholds; approved synthetic/test account; TLS endpoint and egress allow-list; provider retention/data-processing terms reviewed; key supplied through the approved secret manager; authorized operator and provider owner. VoiceStudio results are local technical evidence only and do not satisfy this gate.

**Run:** deploy to the production-equivalent isolated environment; record the release SHA and provider/model/voice identifiers (never key values); run the approved live voice acceptance script against the configured endpoint, then the CER script with an explicitly approved corpus:

```bash
uv sync --frozen --project backend --python 3.11
cd backend
.venv/bin/python -m pytest -q tests/test_voice_openai_provider.py
cd ..
backend/.venv/bin/python ops/voice-evidence/live_acceptance.py --base-url https://<approved-provider>/v1 --report <restricted-evidence-path>/live.json
backend/.venv/bin/python ops/voice-evidence/cer_measurement.py --base-url https://<approved-provider>/v1 --corpus <approved-corpus.jsonl> --report <restricted-evidence-path>/cer.json --artifact-dir <restricted-temp-path>/audio
```

Before running the acceptance command, inject `VOICE_PROVIDER_API_KEY` directly from the approved secret manager into the process environment (no command-line argument or echo); the script forwards it as a bearer header and does not include it in its report. The live-acceptance script's endpoint/configuration must be reviewed before invocation. Capture sanitized request outcomes, provider/model identifiers, audio byte counts, TTS/STT latency, CER distribution, empty/truncated-audio behavior, circuit-breaker behavior, locality capture during active synthesis, and provider privacy/settings evidence. Do not capture real customer speech.

**Pass:** all owner-set thresholds met; no empty/truncated response reported as success; approved text fallback observed on TTS failure; no prohibited egress during synthesis; provider settings and documentation support the locality statement; provider owner signs the E1 report. **Fail/rollback:** stop voice traffic, disable the provider feature/configuration, route users to text path, revoke/rotate exposed provider credentials, preserve sanitized evidence, and open an incident for prohibited egress or data handling.

**Current evidence wording:** E1: technical evidence collected against VoiceStudio (local); owner sign-off PENDING; not valid for any other provider. `VOICE_DATA_REGION` remains unclaimed until capture is clean and provider documentation/settings confirm it.

**Suitability assessment:** `docs/closure/E1_VOICESTUDIO_SUITABILITY.md` records the read-only on-premises assessment (desktop application; concurrency/resources NOT MEASURED; AGPL-3.0 obligations). E1 remains NOT PASSED.

## E2 — human screen-reader review (18 workflows)

**Prerequisites:** reviewer independent of implementation, supported screen reader/browser pair agreed by accessibility owner, staging build identified by SHA, test account with synthetic data, keyboard-only alternative, and the authoritative 18-workflow checklist in `docs/PHASE_10_ACCESSIBILITY_ACCEPTANCE.md`.

**Run:** reviewer executes every workflow in that checklist with screen reader and keyboard. For each, record workflow ID, browser/OS/screen-reader versions, expected and actual announcement/focus/result, pass/fail, defect ID, and sanitized evidence. Re-test every fix on the same workflow. Do not infer a pass from automated accessibility tests.

**Pass:** all 18 workflows pass the human criteria approved by the accessibility owner; no blocking or critical assistive-technology defect remains; reviewer signs dated results. **Fail/rollback:** keep release gated; revert a regression to the last accessible build or disable the affected flow; retain defect records and repeat the human review after fixes.

## E3 — infrastructure, TLS, secrets, monitoring, retention

**Detailed reviewed procedure:** `docs/closure/E3_INFRASTRUCTURE_RUNBOOK.md` (on-premises topology, dynamic `alembic heads`, G18/G19 owner decisions, E4 dependency, no-secrets-in-shell-history, internal-CA TLS, secret storage without a cloud manager, backup location, time sync, voice-host firewall, Argon2 re-benchmark). This section remains the concise gate summary; the reviewed file does not close E3.

**Prerequisites:** isolated production-equivalent hosts; private network; current `backend/docker-compose.prod.yml`; PG16+pgvector and Redis; TLS certificate and proxy; DNS; secret manager; monitoring/alert receiver; named infrastructure and security owners. Confirm `git rev-parse HEAD`, `alembic heads` (one head), and render config with placeholders before provisioning:

```bash
cd backend
uv lock --check
alembic heads
DATABASE_URL='postgresql+asyncpg://placeholder:placeholder@db.invalid:5432/placeholder' \
REDIS_URL='redis://redis.invalid:6379/0' \
SECRET_KEY='placeholder-secret-key-not-for-deployment' \
TENANT_CONTEXT_HMAC_SECRET='<secret-manager-injected-placeholder>' \
POSTGRES_USER='placeholder' POSTGRES_PASSWORD='placeholder-not-a-secret' \
POSTGRES_DB='placeholder' \
REDIS_PASSWORD='placeholder-not-a-secret' \
THROTTLE_ACCOUNT_KEY_SECRET='placeholder-secret-32-chars-minimum' \
METRICS_AUTH_TOKEN='placeholder-metrics-token' \
BACKEND_CORS_ORIGINS='["https://example.invalid"]' \
ENVIRONMENT=production docker compose -f docker-compose.prod.yml config --quiet
```

The config command validates structure only; it is not a deployment. In the approved environment, create a non-login `helix_runtime` role with `NOSUPERUSER NOBYPASSRLS`, a separate migration role, and a distinct test role only in test environments. Inject secrets from the secret manager, never from shell history or committed files. Generate tenant HMAC material inside the secret manager or controlled host using `openssl rand -hex 32`; transfer directly to the secret manager and do not print it. Apply `cd backend && alembic upgrade head` using the migration role; verify one head and runtime-role attributes. Verify TLS certificate chain/expiry, exact CORS origins, trusted proxy list, WebSocket upgrade and origin checks, metrics authentication, encrypted backups, private network exposure, and alert delivery.

**G15 prerequisite:** a database that ever held the public development tenant HMAC key is considered compromised. Quarantine it from production traffic, rotate tenant HMAC state with `backend/scripts/rotate_tenant_secret.py` using the approved migrator DSN and a newly generated secret injected only by the secret manager, invalidate/re-mint tenant sessions, audit access, and obtain security-owner approval before reconnecting. Never reproduce or paste the public key. The rotation invalidates existing tenant tokens; plan re-authentication. A migration hatch is test-only and must be rejected in production.

**Monitoring/retention:** import `backend/ops/monitoring/grafana-multi-agent-dashboard.json`, `grafana-voice-dashboard.json`, and `alerts-multi-agent.yml`; test notification delivery. Verify application, proxy, database, Redis and audit logs have access controls, redaction, secure transport, configured retention/deletion, legal hold, and restore coverage. No log-retention period is prescribed here: G19 requires the operator's documented policy. G18 audit-event horizon/legal hold also needs a named owner decision before production; audit events currently are redacted and retained indefinitely by application logic.

**Pass:** production-like network/TLS, secret lifecycle, least-privilege roles, migrations, RLS, monitoring/alert receipt, log policy, retention values/waiver, and incident/rollback path are recorded and signed by infrastructure/security owners. **Fail/rollback:** remove ingress/traffic, isolate affected DB if G15 or tenant isolation fails, rotate secrets when exposure is possible, restore last known-good image/config, verify health, preserve evidence, and open incident/change records. Do not downgrade or overwrite production data as a routine rollback.

## E4 — production-equivalent restore rehearsal

**Prerequisites:** service owner has approved numeric RPO and RTO; infrastructure owner authorizes a restore to a segregated target; backup encryption/key access and compatible PG16+pgvector image are verified; target has no production ingress; change record and rollback plan approved. Never choose RPO/RTO in this runbook.

**Run:** provision a libpq service entry named `restore_target` from the secret manager with mode 0600, pointing only to the isolated disposable target. Then use `RESTORE_TARGET_ISOLATED=YES PGSERVICE=restore_target scripts/restore_rehearsal.sh <backup.dump> <expected-revision>`. Capture backup age, backup/restore duration, target image/version, migration head, constraint check, required RLS/policy/grant checks, synthetic login/readiness, tenant-isolation checks, and destruction of the isolated target after evidence review. The script refuses to run without the explicit isolated-target marker and service name. Do not put DSNs with credentials in command arguments or shell history.

**Pass:** restored data point satisfies owner-approved RPO; service recovery and verification fit owner-approved RTO; expected single migration head, valid constraints, runtime least privilege, RLS policies, readiness, and cross-tenant denial all pass; service owner and infrastructure owner sign the report. **Fail/rollback:** do not promote the target; keep production untouched; quarantine and destroy the isolated target after preserving approved logs; fix backup/restore process and repeat under a new change record.

## G18/G19 owner decisions and G15 rotation prerequisites

- **G18:** name the audit-retention owner; choose retention horizon, legal-hold behavior, deletion authority and evidence policy. Until decided, application audit rows remain retained indefinitely; this is not owner approval.
- **G19:** name the logging owner; set retention, redaction, access, encryption, residency, deletion and incident hold policy for each log sink. Verify with the actual provider configuration and a deletion/expiry test.
- **G15:** generate a unique production HMAC secret, inject without display, ensure no DB that ever held the dev key is trusted, perform controlled rotation and tenant-session re-mint, and record sanitized before/after state without secret material.

## Manual owner actions and open gates

The GitHub hardening checklist is `docs/closure/GITHUB_HARDENING_CHECKLIST.md`. It is for a repository owner to perform manually; no repository settings are changed here. The approval register remains unsigned. E1–E4, G18/G19 owner decisions, and deployment authorization remain open.

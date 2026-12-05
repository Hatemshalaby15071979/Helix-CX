# Phase 13 — Final External Handoff, Acceptance Governance & Production Go/No-Go

> **Document locations (R11-A, 2026-12-05).** The repository constitution is
> [`../CONSTITUTION.md`](../CONSTITUTION.md); governance, security policy,
> threat model and changelog live under `docs/`; the historical
> `BUILD_LEDGER.md` and `IMPLEMENTATION_STATUS.md` are in
> [`archive/`](archive/README.md). The current truth is
> [`../AGENTS.md`](../AGENTS.md) §1; the active plan is [`../PLAN.md`](../PLAN.md).

**Current decision: CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED.**
**Current Go/No-Go: NO-GO for production deployment.**

## 0. Gate vocabulary and permitted claims (R12-A, 2026-12-05)

A gate is exactly one of three states. An agent may set `SELF-ASSESSED` only
with pasted evidence; only the outside party may set `INDEPENDENTLY_SIGNED`.

| State | Meaning | Who can set it |
|---|---|---|
| OPEN | Nothing done | n/a |
| SELF-ASSESSED | Done by the agents, with evidence, not independent | Agent, with pasted evidence |
| INDEPENDENTLY_SIGNED | A third-party human signed it | Only the outside party |

| Tier | Allowed after the self-assessment | Not allowed |
|---|---|---|
| 0 — portfolio/demo | Show the repo, run demos with synthetic data, present it | Real customer data |
| 1 — closed friendly pilot | A few consenting people you know, on this machine, LAN/VPN only, with a written risk-acceptance note | Public internet exposure, paying clients, sensitive data |
| 2 — commercial use in Egypt or the Gulf | Still needs real legal advice, an independent security test and a human accessibility review | Cannot be reached by simulation |

Permitted statement: "Engineering release candidate with a documented
production gate process; self-assessed; NOT deployed; independent sign-offs
open." The project qualifies for **Tier 0** today; Tier 1 requires the R12
self-assessments to be complete; Tier 2 is not reachable by simulation.
This document is a governance and handoff package. It does not authorize deployment, and no
approval name, signature, or date has been fabricated — the approval register is intentionally empty.

> Superseding note (R9-B5): the historical per-phase counts in §A and the table below are
> phase-local and MUST NOT be quoted as the current suite result. The single dated source is
> [`docs/closure/TEST_COUNTS.md`](closure/TEST_COUNTS.md); the authoritative engineering status is
> [`docs/PRODUCTION_READINESS_AUDIT_2026-11-30.md`](PRODUCTION_READINESS_AUDIT_2026-11-30.md).

---

## A. Executive release status

Helix-CX has passed all engineering acceptance that can legitimately be executed in this
environment: full PostgreSQL (913 passed / 1 skipped / 0 failures), SQLite (841 passed / 73
skipped), security on PostgreSQL (78 passed), browser/accessibility automation (23 passed), real
Redis (9 passed), Agent 109 (109 passed / 8 skipped), focused provider/RLS (16 passed), a current
real-Ollama evaluation (deterministic 1.0, LLM/validated 0.833, 325.6 ms), reproducible local
container build, a verified fresh migration chain at head `a1b2c3d4e5f6`, and an actual *isolated*
backup/restore rehearsal with post-restore RLS validation.

The release is **not** ready for deployment authorization. Four categories of gate remain external
to engineering: live STT/TTS providers, human screen-reader validation, production environment
provisioning (secrets, TLS, proxy, services), and explicit organizational authorization. A passing
test suite does not authorize production deployment. The next organizational action is to execute
the owner handoffs in §D/E and complete the approval register in §G.

---

## B. Repository integrity

| Item | Value |
|---|---|
| Initial branch / HEAD | `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409` |
| Final branch / HEAD | `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged) |
| Initial working tree | 120 dirty entries, 0 staged |
| Final working tree | 121 dirty entries, 0 staged (120 preserved + this report) |
| Phase 12 report identified | `docs/PHASE_12_EXTERNAL_ACCEPTANCE_REPORT.md` (preserved) |
| Prior release artifacts identified | Phase 7–12 reports, evaluation artifacts, ops/monitoring assets (see §E) |
| Phase 13 changes | **One new documentation file only** — this report. No code, test, config, or historical artifact was modified. |
| Documentation defects found | None requiring correction; all referenced paths, config fields, migration heads, and test references validated against the repository |
| Commit / push / tag / deployment | **None** |
| Cloud/paid provisioning / production changes | **None** |
| `BUILD_LEDGER.md`, `IMPLEMENTATION_STATUS.md` | Pre-existing `M` entries, preserved, **not touched** |

No reset, clean, stash, force-checkout, or overwrite was performed at any point in Phases 7–13.

---

## C. Engineering acceptance summary

Established reports are preserved and not rewritten here. Summary of verified evidence:

| Area | Evidence | Source report |
|---|---|---|
| PostgreSQL full regression | 913 passed, 1 skipped, 0 failures | `docs/PHASE_12_EXTERNAL_ACCEPTANCE_REPORT.md` |
| SQLite full regression | 841 passed, 73 skipped, 0 failures | same |
| Security (on genuine PostgreSQL) | 78 passed | same |
| Browser E2E + accessibility automation | 23 passed | same |
| Redis (real service) | 9 passed | same |
| Agent 109 | 109 passed, 8 skipped | same |
| Focused provider/RLS/contamination fix | 16 passed | same |
| Real provider | Ollama `qwen3.5:9b-heretic`, 6 cases, det 1.0 / LLM 0.833 / validated 0.833, 325.6 ms | `backend/evaluation/real_provider/phase12_real_provider_report.json` |
| RLS + migration security | head `a1b2c3d4e5f6`; cross-tenant read/update/delete blocked; missing context fails closed | `docs/PHASE_10_RELEASE_QUALIFICATION_REPORT.md`, `docs/PHASE_10_ACCESSIBILITY_ACCEPTANCE.md` |
| Container | reproducible image `sha256:1c8cb9c14cd...`, non-root uid 1000, healthcheck `/api/v1/health`, port 8000, no embedded secrets, not pushed | `docs/PHASE_11_RELEASE_PACKAGE.md` |
| Backup/restore (isolated) | 92 KB custom dump, 508 ms backup, 6894 ms restore, head/policy/grants/records verified, 0 invalid constraints, RLS re-verified | `docs/PHASE_12_EXTERNAL_ACCEPTANCE_REPORT.md` |

**Scope limitation:** the backup/restore rehearsal proves *isolated* recoverability, not
production disaster recovery. The container build proves reproducibility, not deployment readiness.

---

## D. External blocker register

| Gate | Current status | Owner category | Required input | Closure evidence | Approver |
|---|---|---|---|---|---|
| Real STT | NOT CLOSED — technical evidence only | Provider / infrastructure | OpenAI-compatible STT endpoint + Arabic model | E1: technical evidence collected against VoiceStudio (local); owner sign-off PENDING; not valid for any other provider | Provider/engineering owner (§G) |
| Real TTS | NOT CLOSED — technical evidence only | Provider / infrastructure | OpenAI-compatible TTS endpoint + Arabic voice | E1: technical evidence collected against VoiceStudio (local); owner sign-off PENDING; not valid for any other provider | Provider/engineering owner (§G) |
| Human screen-reader | PARTIAL — NOT RUN | Accessibility reviewer | Trained tester + SR/browser + interactive session | Signed 18-workflow checklist + defect/retest log | Accessibility reviewer (§G) |
| Production infrastructure | PENDING | Infrastructure / operator | Provisioned DB/Redis/secrets/TLS/proxy | Infrastructure validation record | Infrastructure owner (§G) |
| Backup/restore (production) | PENDING (isolated rehearsal PASS) | Infrastructure / operator | Production-equivalent isolated target + approved RPO/RTO | Production-equivalent restore report | Infrastructure owner (§G) |
| Deployment authorization | PENDING | Project owner | All gates above closed | Approved change record | Project owner (§G) |

---

## E. Acceptance procedures (owner handoffs)

### E1. STT/TTS — provider/infrastructure owner

**Current facts (verified from code):** defaults are `VOICE_STT_PROVIDER=disabled` and
`VOICE_TTS_PROVIDER=disabled`; `build_stt_provider()`/`build_tts_provider()` return
`DisabledSTTProvider`/`DisabledTTSProvider` with `health() = ProviderHealth(healthy=False,
detail='disabled')`. Generic `HTTPSTTProvider`/`HTTPTTSProvider` adapters exist and fail closed.
No live endpoints, credentials, Arabic speech models, Python STT modules, or installed Piper voice
exist in the repository. E1: technical evidence was collected against VoiceStudio
(local) on 2026-12-02; owner sign-off is PENDING and the evidence is not valid for
any other provider — see the S1 entry in `docs/closure/evidence.md`.

**Adapter options (do not invent variables):**

Two provider families are supported by `build_stt_provider()` / `build_tts_provider()`:

- `http` — generic JSON contract (`{url}/transcribe`, `{url}/synthesize`,
  `{url}/health`).  The original adapter, unchanged.
- `openai` — OpenAI-compatible contract (`{url}/audio/transcriptions`,
  `{url}/audio/speech`, `{url}/models`).  Added 2026-12-02; supports
  VoiceStudio, faster-whisper servers, OpenAI and any compatible endpoint.

The exact adapter contracts are:

1. **STT, `http` family:** `POST {VOICE_STT_URL}/transcribe` with JSON
   `{"model": <VOICE_STT_MODEL>, "audio": "<hex of raw audio bytes>"}` and expects
   `{"text": str, "language"?: str, "confidence"?: float}`.  Timeout 15 s.
2. **STT, `openai` family:** `POST {VOICE_STT_URL}/audio/transcriptions` with
   a multipart form (`file` = raw PCM16 frames wrapped in WAV at
   `VOICE_STT_SAMPLE_RATE`, `model` = `VOICE_STT_MODEL`,
   `response_format` = `"json"`) and expects `{"text": str, "language"?: str}`.
   Timeout 120 s.
3. **TTS, `http` family:** `POST {VOICE_TTS_URL}/synthesize` with JSON
   `{"text", "language", "voice" (or VOICE_TTS_VOICE), "model" (VOICE_TTS_MODEL),
   "generation_id"}` and expects `{"audio_b64": "<base64 audio>"}`.  Timeout 30 s.
4. **TTS, `openai` family:** `POST {VOICE_TTS_URL}/audio/speech` with JSON
   `{"model": VOICE_TTS_MODEL, "input": text, "voice": (VOICE_TTS_VOICE),
   "response_format": VOICE_TTS_FORMAT}` and streams raw audio bytes back.
   Timeout 180 s.
5. **Health-check expectation:** `http` family → `GET {url}/health`;
   `openai` family → `GET {url}/models`.  Both return `healthy=False` on
   non-200 or HTTP error, with a sanitized code detail.  Timeout 5 s.
6. **Authentication:** the generic adapters send **no** Authorization header
   by default.  The `openai` family adds an optional bearer header when
   `VOICE_PROVIDER_API_KEY` is set (for providers that require one).  The
   operator must still supply an endpoint/proxy that terminates
   authentication (network policy, mTLS, or an authenticating gateway) so
   credentials never enter the application's persistent config beyond the
   optional `VOICE_PROVIDER_API_KEY` field.
7. **Configuration fields (all verified in `app.core.config.Settings`):**
   `VOICE_ENABLED`, `VOICE_STT_PROVIDER` (values: `disabled`, `http`,
   `openai`), `VOICE_TTS_PROVIDER` (same values), `VOICE_STT_URL`,
   `VOICE_TTS_URL`, `VOICE_STT_MODEL`, `VOICE_TTS_MODEL`, `VOICE_TTS_VOICE`,
   `VOICE_PROVIDER_API_KEY`, `VOICE_STT_SAMPLE_RATE`, `VOICE_TTS_FORMAT`,
   `VOICE_DATA_REGION`, `VOICE_PROVIDER_RETENTION_POLICY`, `VOICE_STORE_AUDIO`,
   `VOICE_MAX_AUDIO_BYTES`, `VOICE_MAX_UTTERANCE_SECONDS`,
   `VOICE_SILENCE_THRESHOLD_MS`, `VOICE_NO_SPEECH_TIMEOUT_SECONDS`,
   `VOICE_IDLE_TIMEOUT_SECONDS`, `VOICE_SESSION_TIMEOUT_SECONDS`,
   `VOICE_TICKET_TTL_SECONDS`, `VOICE_TRANSCRIPT_RETENTION_DAYS`.
8. **Arabic model/language requirements:** provider must accept Arabic-language
   audio and emit Arabic text; TTS must accept `language="ar"` with a
   configured Arabic voice.  This is a provider selection decision — no
   vendor is introduced by this document.  The S1 live run used
   VoiceStudio's `whisper-1` alias for STT and `tts-1` alias for TTS, both
   mapping to the active local engine; the operator must select the
   production models.

9. **Audio formats:** the WebSocket sends binary frames as `AudioFrame(data=bytes,
   sample_rate=16000, channels=1)`; per-frame size capped by `VOICE_MAX_AUDIO_BYTES`, aggregate
   capped at 60×, rate limit 100 frames/s. The `http` STT endpoint accepts the raw PCM payload
   (hex-encoded) sent by the adapter; the `openai` STT endpoint accepts a WAV file (the adapter
   wraps the PCM frames using `VOICE_STT_SAMPLE_RATE`). TTS returns audio bytes; for the `http`
   family they are base64-encoded in the JSON body; for the `openai` family they are the raw
   HTTP response body in the container named by `VOICE_TTS_FORMAT`.  The exact output
   container/codec is determined by the provider and must be confirmed
   playback-compatible by the operator.
10. **Network connectivity:** application → provider endpoints over HTTPS in
    production (enforced by the production guardrails in `app/core/config.py`); egress allow-list;
    no customer recordings used as test fixtures.  Local development may use `http://127.0.0.1`
    endpoints.
11. **Acceptance test procedure:** (a) health endpoints return 200 via the adapters; (b) issue a
    voice ticket, open `/sessions/{id}/audio`, stream synthetic Arabic audio, send `finalize`,
    verify the transcript event; (c) send Arabic text, verify synthesized audio bytes reach the
    client; (d) inject timeout/503/malformed responses, verify sanitized `VoiceProviderError` and
    no secret leakage; (e) cancel/barge-in and verify stale chunks are dropped.
    The S1 live run in `docs/closure/evidence.md` exercised items (a), (b) and (c) at the
    provider level; items (d) and (e) are covered by the offline test suite
    (`backend/tests/test_voice_openai_provider.py` and the existing
    `test_voice_unit.py` / `test_voice_api.py` / `test_voice_security.py`).
12. **Evidence to mark PASS:** signed live-provider execution report with latency, transcript
    accuracy on synthetic Arabic fixtures, audio integrity checks, timeout/failure/recovery
    results, and redaction verification.  Stub results never count as PASS.  The S1 entry
    is technical evidence only: E1: technical evidence collected against VoiceStudio
    (local); owner sign-off PENDING; not valid for any other provider.

### E2. Human accessibility — accessibility reviewer

**Current facts:** axe automation, keyboard-only, CDP AX tree and AT-SPI tree inspection (login
page) pass; Orca 50.3 registered; speech-dispatcher not running; no spoken output captured; no
human session. The authoritative checklist is `docs/PHASE_9_SCREEN_READER_CHECKLIST.md` (18
workflows) — use it as the execution artifact; do not duplicate it.

1. **Reviewer requirements:** a trained assistive-technology user, independent of the implementing
   engineering team, who regularly uses a screen reader for productive work.
2. **Environment:** interactive desktop session with a working speech-dispatcher and Orca (or
   NVDA/JAWS on Windows) with speech output enabled and audible; AT-SPI accessible; record SR name
   and version, browser name and version, OS/desktop, and date.
3. **Browser:** Chrome or Firefox with accessibility/renderer accessibility enabled; RTL Arabic
   and LTR English both tested.
4. **Workflows:** the 18 workflows enumerated in the checklist (login → voice/barge-in).
5. **Expected results:** per-workflow expected screen-reader announcements are defined in the
   checklist; record PASS / FAIL / NA for each. Tree inspection does **not** substitute for
   hearing spoken output.
6. **Defect reporting format:** workflow number, environment, steps, actual speech output, expected
   speech output, severity, screenshot/audio if permissible, owner, and date.
7. **Retest criteria:** every FAIL has a linked corrective change and a re-executed PASS before the
   gate closes; NA requires a stated reason.
8. **Sign-off:** named reviewer, date, SR/browser versions, total PASS/FAIL/NA, and explicit
   statement that spoken output was heard. No sign-off is present in the repository yet.

### E3. Production infrastructure — infrastructure/operator

**Verifiable before deployment (already evidenced):** supported runtime (Python 3.11 container,
Python 3.14 dev venv), PostgreSQL 16.16 compatibility, full migration chain to `a1b2c3d4e5f6`,
fresh migration and isolated downgrade/upgrade round trip, runtime role privileges and RLS with
real-PG attack tests, Compose validity with placeholders, 27/27 production config guardrails,
`uv.lock` presence, container build/non-root/healthcheck/assets, monitoring artifact presence.

**Requires a provisioned environment (PENDING):**
- **Environment:** isolated production-grade DB + Redis + app host; non-root runtime.
- **Secrets:** generate and load `SECRET_KEY`, `TENANT_CONTEXT_HMAC_SECRET`,
  `THROTTLE_ACCOUNT_KEY_SECRET`, `DATABASE_URL`, `REDIS_URL` and DB/Redis credentials from the
  secret manager; never in repo or image; rotate per runbook §12.
- **TLS:** valid certificates terminated at a reverse proxy; HTTPS enforced.
- **Reverse proxy:** set `TRUSTED_PROXY_IPS`, `BACKEND_CORS_ORIGINS`; forward forwarded headers
  only from trusted IPs; protect `/metrics` (`METRICS_REQUIRE_AUTH=true`).
- **WebSocket:** forward Upgrade/Connection headers; Origin validated against
  `BACKEND_CORS_ORIGINS`; voice tickets short-lived and single-use (`VOICE_TICKET_TTL_SECONDS`).
- **Migration procedure:** `DATABASE_URL=<admin-url> alembic upgrade head`; expected head
  `a1b2c3d4e5f6`; runtime role NOSUPERUSER/NOBYPASSRLS; verify policy
  `tenant_isolation_resume_dispatches` and grants from migration `a1b2c3d4e5f6`.
- **Health verification:** `/api/v1/health`, `/health/database`, `/health/redis`, authenticated
  `/metrics`; no internal detail leakage.
- **Monitoring:** import `backend/ops/monitoring/grafana-multi-agent-dashboard.json`,
  `grafana-voice-dashboard.json`, and `alerts-multi-agent.yml`; verify alert routing.
- **Rollback:** `alembic downgrade <revision>` with admin credential; HMAC secret rotation required
  after rolling back HMAC-related migrations (runbook §10).
- **Operational ownership:** named on-call/operator for DB, Redis, proxy, app; runbook
  `docs/PHASE_8_OPERATIONS_RUNBOOK.md` is the governing procedure.

### E4. Backup and recovery — infrastructure/operator

Isolated rehearsal PASSED (92 KB custom-format dump, 508 ms backup, 6894 ms restore into a
*separate* database, correct head, policy, grants, verifier function, representative records,
0 invalid constraints, post-restore cross-tenant isolation confirmed). Production recovery is NOT
qualified. Operator procedure:
1. **Scheduling & retention:** service owner approves schedule and retention; no RPO/RTO values
   are asserted by this document.
2. **Secure storage:** encrypted backup storage with restricted access; no plaintext secrets.
3. **Encryption:** encrypt backups at rest and in transit; manage keys in the secret manager.
4. **Restore authorization:** named approver must authorize any restore; never restore over a live
   database without an approved, isolated target.
5. **Isolated restore verification:** restore to an isolated target; verify migration head, policies,
   runtime grants, and RLS as in the Phase 12 rehearsal.
6. **Application recovery:** point app at restored DB (isolated), verify health endpoints and a
   synthetic end-to-end workflow.
7. **Evidence:** signed restore report with timings, head, constraint and RLS checks, and the
   approver's name/date.
8. **Responsibility:** infrastructure owner executes; service owner approves RPO/RTO and the
   restore itself.

---

## F. Release Go/No-Go checklist

**Decision taxonomy:**
- **GO** — only when all mandatory gates are satisfied *and* authorized approvers explicitly
  approve deployment.
- **CONDITIONAL GO** — only when documented residual risks are accepted by responsible owners and
  the organization's release policy permits the exceptions.
- **NO-GO** — required whenever a mandatory security, service, infrastructure, accessibility, or
  authorization gate is unfulfilled.

| Dimension | Prerequisite | Required evidence | Current status |
|---|---|---|---|
| **Engineering acceptance** | All regression suites green; RLS/migration/container evidence | Phase 10/11/12 reports, real-provider artifact | **SATISFIED** |
| **External acceptance — speech** | Live STT and TTS execution through app | Live provider reports | **UNFULFILLED → NO-GO** |
| **External acceptance — accessibility** | Human screen-reader sign-off | Signed 18-workflow record | **UNFULFILLED → NO-GO** |
| **Infrastructure acceptance** | Provisioned secrets, TLS, proxy, DB/Redis, monitoring | Infrastructure validation record | **UNFULFILLED → NO-GO** |
| **Recovery acceptance** | Production-equivalent restore rehearsal | Restore report with owner approval | **UNFULFILLED → NO-GO (isolated rehearsal PASS)** |
| **Organizational authorization** | Project owner approval + change record | Approved change record | **UNFULFILLED → NO-GO** |

**Current Go/No-Go: NO-GO.** A technically passing suite does not authorize deployment. The
engineering dimension is satisfied; four mandatory dimensions are unfulfilled, so GO and
CONDITIONAL GO are not available. The engineering qualification remains
`CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED`; it is not promoted to GO.

**Sequence to reach a GO decision:** close speech gates → human accessibility → infrastructure
provisioning/TLS → production-equivalent recovery → owner change record → re-run this checklist →
explicit GO approval. Conditional GO would additionally require written residual-risk acceptance
from each responsible owner and policy permission for exceptions.

---

## G. Approval register

**Intentionally empty.** No approver names, signatures, or dates are fabricated. The responsible
 individuals must complete these fields after genuine evidence exists.

| Gate | Approver role | Approver name | Signature | Date | Decision (PASS/FAIL/WAIVED) | Evidence reference |
|---|---|---|---|---|---|---|
| STT | Provider/engineering owner | ________________ | ________________ | ____-____-____ | ________ | ________________ |
| TTS | Provider/engineering owner | ________________ | ________________ | ____-____-____ | ________ | ________________ |
| Human accessibility | Accessibility reviewer | ________________ | ________________ | ____-____-____ | ________ | ________________ |
| Production infrastructure | Infrastructure owner | ________________ | ________________ | ____-____-____ | ________ | ________________ |
| Backup/restore (prod) | Infrastructure owner / service owner | ________________ | ________________ | ____-____-____ | ________ | ________________ |
| Residual-risk acceptance (if Conditional GO) | Each responsible owner | ________________ | ________________ | ____-____-____ | ________ | ________________ |
| Deployment authorization | Project owner | ________________ | ________________ | ____-____-____ | ________ | ________________ |

---

## H. Evidence index and final recommendation

### Evidence index (preserved, not duplicated or modified)
| Artifact | Proves | Does not prove | Relevance |
|---|---|---|---|
| `docs/PHASE_7_ACCEPTANCE_REPORT.md` | Phase 7 browser/security acceptance baseline | Later-state behavior | Historical baseline |
| `backend/evaluation/phase7_performance_baseline.json` | Recorded performance baseline | Production performance | Historical baseline |
| `docs/PHASE_8_OPERATIONAL_READINESS_REPORT.md`, `PHASE_8_ACCESSIBILITY_FINDINGS.md`, `PHASE_8_OPERATIONS_RUNBOOK.md` | Operational readiness, a11y findings, runbook procedures | Actual provisioning or human SR acceptance | Governing procedures |
| `docs/PHASE_9_RELEASE_QUALIFICATION_REPORT.md`, `PHASE_9_DEPLOYMENT_PREFLIGHT.md`, `PHASE_9_SCREEN_READER_CHECKLIST.md` | Phase 9 provider/infra evidence; preflight; 18-workflow manual checklist | Human execution of the checklist | Checklist is the reviewer execution artifact |
| `backend/evaluation/real_provider/real_provider_report.json`, `phase10_real_provider_report.json`, `phase12_real_provider_report.json` | Real Ollama embedding/chat/eval at three points; no mocks | Speech STT/TTS; broad model quality | Current provider evidence = Phase 12 artifact |
| `backend/evaluation/a11y/atspi_evidence.json`, `atspi_workflow_evidence.json` | AT-SPI tree inspection (login page) + Orca registration | Spoken output or human usability | Supporting a11y evidence |
| `docs/PHASE_10_RELEASE_QUALIFICATION_REPORT.md`, `PHASE_10_ACCESSIBILITY_ACCEPTANCE.md` | PG failure root-cause fix, full regression, RLS grants migration, a11y status | Human screen-reader acceptance | Current engineering qualification |
| `docs/PHASE_11_RELEASE_PACKAGE.md`, `PHASE_11_CONTROLLED_RELEASE_HANDOFF.md` | Reproducible package, 80-var inventory, preflight, risk register | Provisioned environment or owner approval | Handoff baseline |
| `docs/PHASE_12_EXTERNAL_ACCEPTANCE_REPORT.md` | All feasible external acceptance executed; isolated backup/restore rehearsal; acceptance matrix and owner register | Production DR qualification; live speech; human SR | Current external acceptance record |
| `backend/ops/monitoring/grafana-multi-agent-dashboard.json`, `grafana-voice-dashboard.json`, `alerts-multi-agent.yml` | Monitoring/alert definitions | Alerts actually deployed/routing | Operator import required |
| `backend/uv.lock`, `backend/docker-compose.prod.yml` | Dependency locking; Compose config validity | Runtime deployment readiness | Release artifacts |

### Final recommendation
Retain **`CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED`** and **NO-GO** until genuine
external evidence and explicit owner authorization are obtained. Do not deploy.

---

## Final completion report — definitive external-owner action plan

1. **Current engineering qualification:** CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED
   (engineering dimension satisfied; full evidence in Phase 10/11/12 reports).
2. **Remaining external acceptance gates:** (a) live STT; (b) live TTS; (c) human screen-reader
   review; (d) production infrastructure provisioning; (e) production-equivalent backup/restore;
   (f) explicit deployment authorization.
3. **Responsible owner categories:** provider/infrastructure (speech); accessibility reviewer
   (human SR); infrastructure/operator (provisioning, TLS, recovery); service owner (RPO/RTO and
   restore authorization); project owner (deployment authorization and change record).
4. **Exact actions required:** execute §E1 speech acceptance with real endpoints; complete the §E2
   18-workflow human review; provision per §E3; rehearse production-equivalent recovery per §E4;
   fill the §G approval register.
5. **Evidence required for closure:** live provider execution reports; signed reviewer record with
   defect retests; infrastructure validation record; production-equivalent restore report;
   approved change record.
6. **Current Go/No-Go decision:** **NO-GO** (mandatory external and authorization gates unfulfilled).
7. **Deployment authorization:** **deployment has not been authorized and must not be inferred from
   engineering test results.** After Phase 13, do not open additional broad development phases;
   resume engineering work only if real external acceptance identifies a concrete technical defect
   or integration requirement.

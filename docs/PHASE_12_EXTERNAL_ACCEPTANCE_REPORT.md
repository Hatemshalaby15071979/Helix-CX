# Phase 12 — External Acceptance Execution & Final Release Authorization Readiness

**Decision: CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED.**
This is an evidence-based engineering handoff, **not** deployment authorization. Evidence collected 2026-11-30.

---

## A. Repository integrity

| Item | Value |
|---|---|
| Initial branch / HEAD | `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409` |
| Final branch / HEAD | `main` / `e202e75cecac0751c6fb079c3e3cdcb998c50409` (unchanged) |
| Initial working tree | 119 dirty entries, 0 staged (117 pre-existing + 2 Phase 11 docs) |
| Final working tree | 120 dirty entries, 0 staged (119 preserved + this report; the Phase 12 provider artifact lives inside an already-untracked directory) |
| Pre-existing user modifications | All 119 preserved (incl. `BUILD_LEDGER.md`, `IMPLEMENTATION_STATUS.md` as pre-existing `M` entries — not touched by this phase) |
| Phase 11 deliverables verified present | `docs/PHASE_11_RELEASE_PACKAGE.md`, `docs/PHASE_11_CONTROLLED_RELEASE_HANDOFF.md` |
| Phase 12 changes | **No source-code or test changes.** New evidence artifact `backend/evaluation/real_provider/phase12_real_provider_report.json` and this report. |
| Commit / push / tag / deployment | **None** |
| Production infrastructure changes / paid provisioning | **None** |

Phase 12 was acceptance execution only; no code defect was found requiring a change.

---

## B. Acceptance matrix

| Gate | Evidence | Final status |
|---|---|---|
| Real STT | No endpoint, credential, Arabic STT model, or Python STT module; `build_stt_provider()` → `DisabledSTTProvider`, `health()=healthy=False, detail='disabled'`; no live execution | **BLOCKED** |
| Real TTS | No endpoint, credential, Arabic voice model (piper present but no voice installed); `DisabledTTSProvider`, `health()=healthy=False, detail='disabled'`; no live execution | **BLOCKED** |
| Human screen-reader review | No human reviewer available; speech-dispatcher not running; no spoken Orca output; 18-workflow checklist prepared in `docs/PHASE_9_SCREEN_READER_CHECKLIST.md` | **PARTIAL — NOT RUN** |
| Accessibility automation | axe (5 pages), keyboard-only, CDP AX tree, AT-SPI tree (login page), RTL/LTR, 150% scaling, reduced motion | **PASS (automated/tree) / PARTIAL overall** |
| PostgreSQL | Full suite 913 passed / 1 skipped / 0 failures; RLS attack tests; migration head `a1b2c3d4e5f6` | **PASS** |
| Redis | Real Redis 7 container, 9 passed / 0 failures | **PASS (test service) / PENDING (prod)** |
| Backup | `pg_dump -Fc` custom-format, 92 KB, 508 ms, artifact verified via `pg_restore -l` | **PASS (isolated)** |
| Restore | `pg_restore` into separate isolated DB, 6894 ms; head, policy, grants, records, constraints verified; RLS re-verified post-restore | **PASS (isolated)** |
| Container | Reproducible build (identical image ID `sha256:1c8cb9c14cd...`), non-root uid 1000, healthcheck, port 8000 only, no embedded secrets; not pushed | **PASS (local) / PENDING (deployment)** |
| TLS/reverse proxy | Compose config valid with placeholders; runbook documents trusted proxy + WS forwarding; no live proxy | **CONFIG VERIFIED / PENDING (prod)** |
| Production provisioning | No real secrets, DB/Redis provisioning, or TLS proxy present | **PENDING** |
| Deployment authorization | Explicitly out of scope; no authorization granted | **PENDING** |

### Workstream A detail — speech capability matrix
| Capability | Implementation | Configuration | Live test | Status |
|---|---|---|---|---|
| STT | `SpeechToTextProvider` protocol + `DisabledSTTProvider` + `HTTPSTTProvider` (fail-closed) | `VOICE_STT_PROVIDER=disabled`, `VOICE_STT_URL=""`, `VOICE_STT_MODEL=""` | None | **BLOCKED** |
| TTS | `TextToSpeechProvider` protocol + `DisabledTTSProvider` + `HTTPTTSProvider` (fail-closed) | `VOICE_TTS_PROVIDER=disabled`, `VOICE_TTS_URL=""`, `VOICE_TTS_MODEL=""` | None | **BLOCKED** |
| Arabic recognition | Requires configured external STT model; whisper/faster-whisper/speech_recognition not installed | Requires `VOICE_STT_PROVIDER=http` + endpoint + credentials | None | **BLOCKED** |
| Arabic speech output | Requires configured external TTS voice; `piper` binary present but no `.onnx` voice model installed or wired to the adapter | Requires `VOICE_TTS_PROVIDER=http` + endpoint + voice + credentials | None | **BLOCKED** |
| Provider failure handling | Disabled providers fail closed; HTTP adapters classify malformed/upstream errors with sanitized messages (local-stub tests pass) | N/A | Stub only | **PASS (stub) / BLOCKED (live)** |

Distinction honored: disabled behavior, local-stub fault paths, real Ollama calls, and application
end-to-end speech acceptance are reported separately. No stub execution was called real speech.

**Operator procedure to unblock (no new vendor introduced):**
1. Provision an STT and TTS endpoint with Arabic support and credentials in the secret manager; set
   `VOICE_ENABLED=true`, `VOICE_STT_PROVIDER=http`, `VOICE_TTS_PROVIDER=http`, `VOICE_STT_URL`,
   `VOICE_TTS_URL`, `VOICE_STT_MODEL`, `VOICE_TTS_MODEL`, `VOICE_TTS_VOICE`, `VOICE_DATA_REGION`,
   `VOICE_PROVIDER_RETENTION_POLICY` (config field names verified from `app.core.config.Settings`).
2. Verify connectivity and authenticated health without printing secrets.
3. Execute non-sensitive synthetic Arabic audio through STT and Arabic text through TTS; validate
   transcript, audio format/integrity, latency, timeouts, failure classification, recovery, and
   redaction through the application voice WebSocket workflow.
4. Record a live-provider acceptance report; only then may STT/TTS be marked PASS.

---

## C. Detailed test records

| # | Command / procedure | Environment | Result | Pass | Fail | Skip | Duration | Evidence |
|---|---|---|---|---|---|---|---|---|
| 1 | `pytest tests/agents -q` | venv | PASS | 109 | 0 | 8 | 7.46s | run output |
| 2 | `pytest -q` | SQLite + disposable Redis | PASS | 841 | 0 | 73 | 324.70s (5:24) | run output |
| 3 | `pytest tests/test_browser_e2e.py tests/test_phase8_accessibility.py -q` | real Chrome 158 + uvicorn | PASS | 23 | 0 | 0 | 129.42s (2:09) | run output |
| 4 | `pytest tests/test_phase3f_rate_limit.py -q` | real Redis 7 container | PASS | 9 | 0 | 0 | 0.90s | run output |
| 5 | 6 security modules `-q` (with PG env) | isolated PG `helix_p12` | PASS | 78 | 0 | 0 | 5.44s | run output |
| 6 | `pytest -q` | isolated PG `helix_p12` head `a1b2c3d4e5f6`, Redis, Ollama | PASS | 913 | 0 | 1 | 343.10s (5:43) | run output |
| 7 | focused provider + RLS + checkpoint tests | freshly migrated PG | PASS | 16 | 0 | 0 | 6.33s | run output |
| 8 | `pytest tests/test_production_config.py -q` | venv | PASS | 27 | 0 | 0 | 0.22s | run output |
| 9 | `docker compose -f docker-compose.prod.yml config --quiet` | safe placeholders only | PASS (rc=0) | — | — | — | — | run output |
| 10 | real-provider eval `--limit 6` | Ollama `qwen3.5:9b-heretic` + `nomic-embed-text:latest` | PASS | 6 cases | 0 | — | — | `phase12_real_provider_report.json` (det 1.0, LLM 0.833, validated 0.833, 325.6 ms) |
| 11 | fresh migration `alembic upgrade head` | isolated PG `helix_p12_src` | PASS, head `a1b2c3d4e5f6` | — | — | — | — | command output |
| 12 | backup `pg_dump -Fc` → verify `pg_restore -l` | isolated `helix_p12_src` | PASS, 92 KB | — | — | — | 508 ms | `/tmp/opencode/p12_backup/p12_backup.dump` |
| 13 | restore `pg_restore` into separate DB | isolated `helix_p12_dst` | PASS; head `a1b2c3d4e5f6`, policy + grants + verifier present, 2 tenants + 1 approval restored, 0 invalid constraints, 25 tables | — | — | — | 6894 ms | direct DB validation |
| 14 | RLS probe on restored DB | `helix_runtime_test` role | cross-tenant read/update/delete=0, missing-context=0, correct-tenant=1 | — | — | — | — | direct asyncpg probe |
| 15 | `docker build -q -t helix-cx:phase12-verify .` | local Docker | PASS; image ID identical to Phase 11 `sha256:1c8cb9c14cd...` | — | — | — | 3s (cached) | image inspect |

Notes:
- Security tests #5 initially reported 74 passed / 4 skipped when run without a PostgreSQL URL;
  the 4 skips were PostgreSQL-specific (concurrent redemption, pgvector). Re-run with genuine
  PostgreSQL yielded 78 passed / 0 skipped. No assertions were weakened and no failures suppressed.
- The Phase 10 order-dependency fix is confirmed: test #6 ran within the full suite and test #7 ran
  alongside the real-provider and RLS tests with zero failures.
- Focused RLS tests require a migrated DB (session conftest `drop_all` at teardown); re-migration
  before focused runs is documented in `docs/PHASE_11_CONTROLLED_RELEASE_HANDOFF.md`.

---

## D. External owner register

| Gate | Required action | Owner category | Required resource / credential | Acceptance criterion | Closure evidence | Status |
|---|---|---|---|---|---|---|
| STT provider | Configure HTTP STT adapter + Arabic model; run real Arabic audio eval | Provider / engineering | STT endpoint, model, credentials, data-handling policy | Transcript correct; timeouts/failure/recovery/redaction verified | Live-provider acceptance report | BLOCKED |
| TTS provider | Configure HTTP TTS adapter + Arabic voice; run real Arabic speech eval | Provider / engineering | TTS endpoint, voice, credentials | Audio valid; Arabic output correct; failure/recovery verified | Live-provider acceptance report | BLOCKED |
| Human screen-reader | Complete 18-workflow checklist with a trained SR user | Accessibility reviewer | Trained tester, SR + browser, interactive session | All 18 workflows PASS or defects logged and retested | Signed checklist + defect log | PARTIAL — NOT RUN |
| Production provisioning | Provision DB roles, secrets, Redis auth, TLS proxy, trusted IPs | Infrastructure / operator | Secret manager, DB/Redis infra, TLS certs | Preflight #6/#8/#14 in Phase 11 handoff all PASS | Provisioning record + config evidence | PENDING |
| Backup/restore (prod topology) | Rehearse encrypted restore in isolated target with production-like settings | Infrastructure / operator | Backup storage, isolated target | Head/policy/grants/records verified post-restore (as done in #13) | Restore verification report | PASS (isolated) / PENDING (prod) |
| TLS / reverse proxy | Deploy TLS termination, WS forwarding, metrics auth | Infrastructure / operator | Certificates, proxy config | HTTPS + WS handshake + `/metrics` auth verified | Proxy verification record | PENDING |
| Deployment authorization | Written owner sign-off after all gates close | Project owner / operator | Authorized decision maker | Explicit written approval | Authorization record | PENDING |

Reviewer handoff (accessibility): the existing 18-workflow checklist in
`docs/PHASE_9_SCREEN_READER_CHECKLIST.md` is the execution artifact — do not duplicate it. It
records the tester, SR/browser versions, date, and PASS/FAIL/NA per workflow; defects are logged
and retested before closure. No new accessibility documentation is produced by this phase.

---

## E. Final release decision

**CONDITIONALLY QUALIFIED — EXTERNAL ACCEPTANCE REQUIRED.**

Rationale:
- All technically feasible work was executed independently: speech provider re-assessment,
  accessibility environment reinspection, infrastructure/migration verification, an actual
  isolated backup + restore rehearsal with post-restore RLS validation, container reproducibility
  and secret scan, and the full established regression battery. No code defect was found.
- Engineering acceptance is current and strong: PostgreSQL **913 passed / 1 skipped / 0 failures**,
  SQLite **841 passed / 73 skipped / 0 failures**, security **78 passed**, browser/a11y **23 passed**,
  Redis **9 passed**, agent **109 passed / 8 skipped**, focused provider/RLS **16 passed**, real
  Ollama evaluation PASS.
- Backup/restore progressed from PENDING to **PASS in an isolated environment** with concrete
  timing and post-restore evidence; production-topology rehearsal remains an operator task.
- The remaining gates — live speech providers, human screen-reader validation, production
  provisioning/TLS, and explicit deployment authorization — require external credentials, a human
  reviewer, or owner authority. They cannot be closed by engineering test results, and deployment
  authorization is **never inferred** from them.

**Closure path:** close the gates in §D (STT/TTS → human SR → provisioning/TLS → production restore
rehearsal), then obtain the project owner's explicit written authorization before any deployment.
Do not deploy.

# Phase 8 — Execution Plan (concrete, evidence-driven)

Baseline: `main@e202e75cecac0751c6fb079c3e3cdcb998c50409`, 96 dirty entries preserved.

| Workstream | Action | Evidence | Expected status |
|---|---|---|---|
| A Provider readiness | Inspect Ollama (LLM/embeddings) and generic HTTP STT/TTS adapters; test config validation, fail-closed defaults, secret non-leakage, graceful init/shutdown, local-mock HTTP adapter integration. Do NOT fabricate credentials. | Tests + provider check output | Real-provider BLOCKED; config/failure paths PASS |
| B Accessibility | Keyboard-only workflows, focus order/modal focus, skip link, accessible names, dynamic updates, RTL/LTR, text scaling, axe-core rerun, CDP AX-tree inspection (screen-reader-consumed tree). Orca is installed but cannot drive headless Chrome via AT-SPI; no screen-reader claim. | Selenium + axe + CDP AX tree | PASS only if evidence supports; else PARTIAL |
| C Operator readiness | Startup/shutdown/health/config validation tests; focused operations runbook with env vars, migrations, Redis, TLS/reverse proxy, WS, health, troubleshooting, shutdown/recovery, backup/restore, security procedures, preflight checklist. | Tests + runbook | Operator readiness implementation ready; deployment PENDING |
| D Regression | Agent, browser E2E, voice, frontend, security, PG (real), SQLite, Redis, accessibility. | Test commands + counts | Verify Phase 7 intact |
| E Report | `docs/PHASE_8_OPERATIONAL_READINESS_REPORT.md` with acceptance matrix, test record, risks, decision. | Report | Completion |

Scope discipline: no new provider vendor, no framework change, no unrelated refactoring, no deployment.

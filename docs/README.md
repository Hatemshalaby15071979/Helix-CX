# Helix-CX documentation index

This index points at every document under `docs/`. The product overview and
current status are in the root [`README.md`](../README.md).

Four rules matter when reading these files:

- **The root document set is exactly four files.** [`../AGENTS.md`](../AGENTS.md)
  (agent entry point and live status), [`../CONSTITUTION.md`](../CONSTITUTION.md)
  (rules), [`../README.md`](../README.md) (product and public status), and
  [`../PLAN.md`](../PLAN.md) (the only active plan). Everything else lives here.
- **Phase reports are dated evidence, not a live dashboard.** A completion
  report describes the state at the commit and date it names. Do not read an
  old green result as the current one.
- **Only the governance package and the closure log state current release
  status.** Those are `PHASE_13_FINAL_RELEASE_GOVERNANCE.md` and
  `closure/evidence.md`. The decision there is currently **NO-GO for
  production**, pending external gates.
- **Migration heads named in older reports are historical.** The current head
  is whatever `alembic heads` prints; this repository requires exactly one.
- **Nothing in [`archive/`](archive/README.md) is authoritative.** Archived
  plans and status snapshots are history; never follow them.

## Start here

| Document | What it is |
|---|---|
| [`../AGENTS.md`](../AGENTS.md) | Agent entry point: current status, rules, documentation map, sign-in/out, activity log |
| [`../PLAN.md`](../PLAN.md) | The only active execution plan: stages, owners, commands, gates |
| [`../README.md`](../README.md) | Product overview, quick start, honest status |
| [`PROJECT_OVERVIEW.md`](PROJECT_OVERVIEW.md) | One-page orientation: problem, architecture, what was built, what was verified, what is open |
| [`DECISIONS.md`](DECISIONS.md) | Ten design decisions with the rejected alternative and the reason |
| [`DEV_SETUP.md`](DEV_SETUP.md) | The single development bootstrap (Python 3.11, `uv sync --frozen`) and drift checks |
| [`../CONSTITUTION.md`](../CONSTITUTION.md) | The rules this repository is held to |
| [`GOVERNANCE.md`](GOVERNANCE.md) | Scope, stack and governance invariants |
| [`PHASE_13_FINAL_RELEASE_GOVERNANCE.md`](PHASE_13_FINAL_RELEASE_GOVERNANCE.md) | Current release status, external gates, empty approval register |
| [`closure/evidence.md`](closure/evidence.md) | Append-only, dated closure evidence with commands and results |
| [`PHASE_8_OPERATIONS_RUNBOOK.md`](PHASE_8_OPERATIONS_RUNBOOK.md) | Operator procedures: config, migrations, retention, rotation, rollback |
| [`SECURITY_HARDENING.md`](SECURITY_HARDENING.md) | Security controls and their evidence |
| [`SECURITY.md`](SECURITY.md) | Vulnerability reporting and supported deployment boundary |
| [`THREAT_MODEL.md`](THREAT_MODEL.md) | Threat model derived from the real code |
| [`CHANGELOG.md`](CHANGELOG.md) | Release history, including rc1 and rc2 |

## Compliance pack (R12-B)

All files in `compliance/` carry the header **"Self-prepared, not legal advice,
not reviewed by a lawyer."** Every legal citation is `UNVERIFIED` — see
[`compliance/SOURCES.md`](compliance/SOURCES.md) for the fetch log and why.

| Document | What it covers |
|---|---|
| [`compliance/SOURCES.md`](compliance/SOURCES.md) | Official-text fetch log; what was read, what was blocked, what is unverified |
| [`compliance/OBLIGATIONS_MATRIX.md`](compliance/OBLIGATIONS_MATRIX.md) | 22 control requirements → code location → test → status; gated in CI |
| [`compliance/PRIVACY_NOTICE.en.md`](compliance/PRIVACY_NOTICE.en.md) | Privacy notice template (English) |
| [`compliance/PRIVACY_NOTICE.ar.md`](compliance/PRIVACY_NOTICE.ar.md) | Privacy notice template (Arabic) |
| [`compliance/RECORDS_OF_PROCESSING.md`](compliance/RECORDS_OF_PROCESSING.md) | Records of processing activities (RoPA) |
| [`compliance/DPIA.md`](compliance/DPIA.md) | Impact assessment with residual risks D1–D10 |
| [`compliance/RETENTION_SCHEDULE.md`](compliance/RETENTION_SCHEDULE.md) | Retention periods as enforced by the code |
| [`compliance/BREACH_RUNBOOK.md`](compliance/BREACH_RUNBOOK.md) | Breach steps; notification clock deliberately blank |
| [`compliance/CROSS_BORDER_REGISTER.md`](compliance/CROSS_BORDER_REGISTER.md) | What leaves the host (default: nothing) and the vendor table |
| [`compliance/PILOT_CONSENT.md`](compliance/PILOT_CONSENT.md) | Bilingual pilot consent form |
| [`compliance/PILOT_TERMS.md`](compliance/PILOT_TERMS.md) | Pilot terms for friendly users |
| [`compliance/RISK_ACCEPTANCE.md`](compliance/RISK_ACCEPTANCE.md) | Owner risk acceptance for a Tier 1 pilot (signature blank) |
| [`closure/verification/COMPLIANCE_ATTACK_BRIEF.md`](closure/verification/COMPLIANCE_ATTACK_BRIEF.md) | The ten objections a reviewer would raise |
| [`closure/verification/SECURITY_ATTACK_BRIEF.md`](closure/verification/SECURITY_ATTACK_BRIEF.md) | Brief for an independent second-agent security pass (no prior findings disclosed) |
| [`closure/E2_SELF_TEST_GUIDE.md`](closure/E2_SELF_TEST_GUIDE.md) | Owner script for the 18-workflow Orca screen-reader self-test |
| [`closure/E1_ACCEPTANCE_PACK.md`](closure/E1_ACCEPTANCE_PACK.md) | E1 speech-provider acceptance pack: pinned artefacts, licences, D6 thresholds, N6/N8 caveats, empty signature block |
| [`closure/E3_INFRASTRUCTURE_RUNBOOK.md`](closure/E3_INFRASTRUCTURE_RUNBOOK.md) | Provisioned-pilot runbook and the §15 pass/fail criteria |
| [`closure/SELF_ASSESSMENT_SUMMARY.md`](closure/SELF_ASSESSMENT_SUMMARY.md) | Consolidated R12 self-assessment evidence (R12-A through R12-G; R12-H/I corrections in `closure/evidence.md`) |

The tools are operator CLI only: `python -m app.services.dsr export|erase|consent`.

## Architecture

| Document | What it covers |
|---|---|
| [`PHASE_4_AGENT_ARCHITECTURE.md`](PHASE_4_AGENT_ARCHITECTURE.md) | Original agent architecture |
| [`PHASE_4_3_AGENT_ARCHITECTURE.md`](PHASE_4_3_AGENT_ARCHITECTURE.md) | Multi-agent supervisor and specialist design |
| [`PHASE_4_4_COORDINATION_ARCHITECTURE.md`](PHASE_4_4_COORDINATION_ARCHITECTURE.md) | Inter-agent coordination |
| [`PHASE_4_4_EVALUATION_METHODOLOGY.md`](PHASE_4_4_EVALUATION_METHODOLOGY.md) | Coordination evaluation method |
| [`PHASE_4_5_EVALUATION_METHODOLOGY.md`](PHASE_4_5_EVALUATION_METHODOLOGY.md) | Later evaluation methodology |
| [`PHASE_4_2_TENANT_IDENTITY_ADR.md`](PHASE_4_2_TENANT_IDENTITY_ADR.md) | Decision record for tenant identity and HMAC context |
| [`PHASE_5_VOICE_ARCHITECTURE.md`](PHASE_5_VOICE_ARCHITECTURE.md) | Voice session, ticket and provider design |
| [`PHASE_6_FRONTEND_ARCHITECTURE.md`](PHASE_6_FRONTEND_ARCHITECTURE.md) | Jinja2/HTMX frontend and accessibility design |

## Operations, deployment and security

| Document | What it covers |
|---|---|
| [`DEPLOYMENT.md`](DEPLOYMENT.md) | Deployment architecture and preflight |
| [`PHASE_9_DEPLOYMENT_PREFLIGHT.md`](PHASE_9_DEPLOYMENT_PREFLIGHT.md) | Preflight checks and expected values |
| [`PHASE_11_RELEASE_PACKAGE.md`](PHASE_11_RELEASE_PACKAGE.md) | Reproducible release package and configuration inventory |
| [`PHASE_11_CONTROLLED_RELEASE_HANDOFF.md`](PHASE_11_CONTROLLED_RELEASE_HANDOFF.md) | Controlled handoff and residual risks |
| [`PHASE_4_2_PRODUCTION_ROLLOUT_RUNBOOK.md`](PHASE_4_2_PRODUCTION_ROLLOUT_RUNBOOK.md) | Production rollout procedure |
| [`OPERATIONAL_READINESS.md`](OPERATIONAL_READINESS.md) | Operational readiness checklist |
| [`OBSERVABILITY.md`](OBSERVABILITY.md) | Metrics, traces, health probes and alerts |
| [`REVERSE_PROXY.md`](REVERSE_PROXY.md) | TLS, proxy headers and WebSocket forwarding |
| [`POSTGRESQL_ROLLBACK_RUNBOOK.md`](POSTGRESQL_ROLLBACK_RUNBOOK.md) | PostgreSQL rollback procedure |
| [`RLS_ROLLBACK.md`](RLS_ROLLBACK.md) | Row-level-security rollback procedure |
| [`CREDENTIAL_HYGIENE.md`](CREDENTIAL_HYGIENE.md) | Secret handling and rotation rules |
| [`CDN_SUPPLY_CHAIN.md`](CDN_SUPPLY_CHAIN.md) | Frontend dependency and supply-chain controls |
| [`CSP_HTMX_BROWSER_TEST.md`](CSP_HTMX_BROWSER_TEST.md) | Real-browser CSP/HTMX test evidence |
| [`CSP_NONCE_BROWSER_TEST.md`](CSP_NONCE_BROWSER_TEST.md) | CSP nonce browser evidence |

## Acceptance and qualification

| Document | What it records |
|---|---|
| [`PHASE_7_ACCEPTANCE_REPORT.md`](PHASE_7_ACCEPTANCE_REPORT.md) | Browser, security and performance acceptance baseline |
| [`PHASE_9_RELEASE_QUALIFICATION_REPORT.md`](PHASE_9_RELEASE_QUALIFICATION_REPORT.md) | Provider and infrastructure qualification |
| [`PHASE_10_RELEASE_QUALIFICATION_REPORT.md`](PHASE_10_RELEASE_QUALIFICATION_REPORT.md) | Regression, RLS grants and release qualification |
| [`PHASE_10_ACCESSIBILITY_ACCEPTANCE.md`](PHASE_10_ACCESSIBILITY_ACCEPTANCE.md) | Automated accessibility acceptance and its limits |
| [`PHASE_8_ACCESSIBILITY_FINDINGS.md`](PHASE_8_ACCESSIBILITY_FINDINGS.md) | Accessibility findings |
| [`PHASE_9_SCREEN_READER_CHECKLIST.md`](PHASE_9_SCREEN_READER_CHECKLIST.md) | The 18-workflow human screen-reader gate (not yet executed) |
| [`PHASE_12_EXTERNAL_ACCEPTANCE_REPORT.md`](PHASE_12_EXTERNAL_ACCEPTANCE_REPORT.md) | Feasible external acceptance and isolated restore rehearsal |
| [`BASELINE_AUDIT.md`](BASELINE_AUDIT.md) | Early baseline audit |

## Phase completion history

These are historical records. They are linked for traceability and have not
been rewritten.

- Phase 4.2: [1](PHASE_4_2_1_REMEDIATION_REPORT.md),
  [2 completion](PHASE_4_2_2_COMPLETION_REPORT.md),
  [2 final closure](PHASE_4_2_2_FINAL_CLOSURE_REPORT.md),
  [3 completion](PHASE_4_2_3_COMPLETION_REPORT.md),
  [3 final acceptance](PHASE_4_2_3_FINAL_ACCEPTANCE_REPORT.md),
  [4](PHASE_4_2_4_ACCEPTANCE_REPORT.md),
  [5](PHASE_4_2_5_FINAL_ACCEPTANCE_REPORT.md),
  [6](PHASE_4_2_6_FINAL_ACCEPTANCE_REPORT.md),
  [7](PHASE_4_2_7_COMPLETION_REPORT.md),
  [8](PHASE_4_2_8_FINAL_ACCEPTANCE_REPORT.md),
  [9](PHASE_4_2_9_COMPLETION_REPORT.md),
  [10](PHASE_4_2_10_COMPLETION_REPORT.md)
- Phase 4.3: [completion](PHASE_4_3_COMPLETION_REPORT.md)
- Phase 4.4: [completion](PHASE_4_4_COMPLETION_REPORT.md)
- Phase 4.5: [completion](PHASE_4_5_COMPLETION_REPORT.md)
- Phase 5: [completion](PHASE_5_COMPLETION_REPORT.md)
- Phase 6: [frontend completion](PHASE_6_FRONTEND_COMPLETION_REPORT.md)
- Phase 8: [execution plan](PHASE_8_EXECUTION_PLAN.md),
  [operational readiness report](PHASE_8_OPERATIONAL_READINESS_REPORT.md)

## Repository-level records

- [`../AGENTS.md`](../AGENTS.md) — agent entry point, current status, activity log
- [`../PLAN.md`](../PLAN.md) — the only active execution plan
- [`../CONSTITUTION.md`](../CONSTITUTION.md) — the rules
- [`archive/README.md`](archive/README.md) — historical documents (not authoritative)
- [`archive/BUILD_LEDGER.md`](archive/BUILD_LEDGER.md) — historical build entries
- [`archive/IMPLEMENTATION_STATUS.md`](archive/IMPLEMENTATION_STATUS.md) — historical status snapshot
- [`archive/PLAN_2026-11-27_ORIGINAL.md`](archive/PLAN_2026-11-27_ORIGINAL.md) — original implementation plan
- [`../backend/REPO_STRUCTURE.md`](../backend/REPO_STRUCTURE.md) — file and data-model reference

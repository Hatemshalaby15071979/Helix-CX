# Deployment / recovery change record

**Status:** Draft template — owner authorization required before execution.

## Identification

- Change ID:
- Service/environment:
- Change type (deployment / restore rehearsal / secret rotation / rollback):
- Proposed UTC window:
- Commit SHA and image digest:
- Operator:
- Service owner:
- Approver(s):
- Related incident/ticket:

## Scope and impact

- Purpose and exact components:
- User/customer impact:
- Data sensitivity and synthetic-data confirmation:
- External gates affected (E1/E2/E3/E4):
- Dependencies and maintenance window:

## Prerequisites and evidence

- Approved plan/runbook:
- RPO (owner approved, if recovery):
- RTO (owner approved, if recovery):
- Backup/snapshot identifier (no credentials):
- TLS, secret-manager, role/RLS, monitoring checks:
- Test and CI links:
- Argon2 benchmark (hardware, parameters, hash/verify timings):
- Secret values excluded: yes/no

## Execution

| UTC timestamp | Operator | Exact command/action (redacted) | Result/exit code | Evidence link |
|---|---|---|---|---|
| | | | | |

## Acceptance and rollback

- Pass criteria and owner thresholds:
- Health/readiness, migration head, RLS/tenant checks:
- Monitoring/alert confirmation:
- Rollback trigger:
- Rollback steps and responsible operator:
- Rollback result / residual risk:

## Outcome and approvals

- Outcome: NOT RUN / PASS / FAIL / ROLLED BACK
- Deviations/incidents:
- Follow-up owner and due date:
- Operator sign-off / UTC:
- Service owner sign-off / UTC:
- Security/infrastructure sign-off / UTC:
- Deployment authorization / UTC:

# Breach response runbook

> **Self-prepared, not legal advice, not reviewed by a lawyer.**
> The notification deadlines below are **blank on purpose**. No official text
> was readable when this was written (`SOURCES.md`), so no deadline is asserted.

**Version:** 0.1 (2026-12-05)
**Owner:** `[OWNER NAME]` — the only person who can declare a breach
**Backup contact:** `[NAME / CHANNEL]`

## 1. What counts as a breach here

Any of: unauthorised access to a tenant's conversations, transcripts, audio or
approvals; loss of a database dump or audio directory; a leaked secret or token;
a cross-tenant read or write; a malicious tool action executed without approval;
a public exposure of the service.

## 2. Detect

| Signal | Where |
|---|---|
| `audit_events` rows with unusual actor, IP or action | database |
| Authentication failures / throttle trips | application logs |
| Cross-tenant denial errors | application logs |
| Unexpected outbound connection | host firewall logs |
| Alert firing | Prometheus rule (R12-F) |
| A person reporting it | any channel |

## 3. Contain (first 60 minutes)

1. Write down the time you first knew. That timestamp starts every clock.
2. If a credential may be exposed: rotate it (`scripts/rotate_tenant_secret.sh`
   for the tenant HMAC secret; replace provider keys in the environment file).
3. If the host may be compromised: stop the service, keep the disk for evidence,
   do not wipe.
4. If a tenant is affected: set `LEGAL_HOLD=true` so the retention worker cannot
   delete the evidence you will need.
5. Preserve logs before restarting anything: copy the log directory and the
   database to a read-only path.

## 4. Assess

| Question | Answer |
|---|---|
| Which tenants and how many subjects? | |
| Which categories (identity, content, voice, approvals)? | |
| Was data exfiltrated, or only exposed internally? | |
| Is the data still recoverable / was it encrypted at rest? | |
| Could it lead to identity theft, financial loss or distress? | |

Record the answers in the incident file, not in chat.

## 5. Notify — clock to be confirmed

| Recipient | Deadline | Source | Confirmed by |
|---|---|---|---|
| Egyptian regulator | `[CLOCK TO BE CONFIRMED]` | article `UNVERIFIED` | lawyer, date |
| Saudi regulator (SDAIA) | `[CLOCK TO BE CONFIRMED]` | article `UNVERIFIED` | lawyer, date |
| UAE regulator | `[CLOCK TO BE CONFIRMED]` | article `UNVERIFIED` | lawyer, date |
| Affected data subjects | `[CLOCK TO BE CONFIRMED]` | article `UNVERIFIED` | lawyer, date |

**Do not fill these from memory.** A wrong deadline is worse than an explicit
blank, because it looks authoritative. Until a lawyer confirms them, the
operating rule is: notify the owner immediately, and treat every hour as
counting against the shortest plausible deadline.

Notification content, once the clock is known: what happened, when, which data,
what has been done, what the subject should do, a contact point.

## 6. Record

Open a file under `docs/closure/incidents/YYYY-MM-DD-<slug>.md` with: timeline,
affected tenants (ids only, no subject names), categories, containment actions,
notification decisions and their basis, and the follow-up owner.

Add a row to `docs/closure/PENTEST_PACK/REMEDIATION_TRACKING.md` if the breach
came from a defect.

## 7. Learn

Within 14 days: root cause, the control that failed, the test that would have
caught it, and a small commit that adds that test. A breach with no new test is
not closed.

## 8. What this runbook does not do

It does not automate detection or notification. Matrix row 15 is `PARTIAL` for
that reason. It does not tell you whether a particular event is notifiable —
that is a legal judgement the owner must make with counsel.

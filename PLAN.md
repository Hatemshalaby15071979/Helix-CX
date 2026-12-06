# PLAN.md — Helix-CX production readiness execution plan (R11)

**Status: ACTIVE.** This is the only plan an agent should follow.
**Supersedes:** [`docs/archive/PLAN_2026-11-27_ORIGINAL.md`](docs/archive/PLAN_2026-11-27_ORIGINAL.md),
[`docs/archive/PLAN_R0_R8.md`](docs/archive/PLAN_R0_R8.md),
[`docs/archive/PLAN_R9.md`](docs/archive/PLAN_R9.md).
**Owner:** Hatem Shalaby.
**Prepared:** 2026-12-05 by CodeBuddy (DeepSeek-V4.1-Flash), at the owner's
request to make the remaining path executable by several agents in parallel.
**Read order:** [`CONSTITUTION.md`](CONSTITUTION.md) → this file →
[`AGENTS.md`](AGENTS.md) → [`README.md`](README.md).

**R12 pointer:** the owner's self-assessment instruction is saved in
[`docs/archive/PLAN_R12_SELF_ASSESSMENT.md`](docs/archive/PLAN_R12_SELF_ASSESSMENT.md).

---

## 0. How to use this file (every agent, every session)

1. Run the preflight: `bash scripts/agent_preflight.sh`.
2. Read [`AGENTS.md`](AGENTS.md) §1 (current truth) and §4 (claim table).
3. Claim **one** stage in `AGENTS.md` §4 and add a sign-in entry with the UTC
   time, your agent/client, scope, baseline HEAD, branch, files owned, and
   do-not-touch list.
4. Execute only that stage. Run the commands; do not simulate them.
5. Append evidence to [`docs/closure/evidence.md`](docs/closure/evidence.md)
   with the command and its real output.
6. Update `AGENTS.md` §1 if the status changed; update `README.md` only if the
   user-facing status changed.
7. Sign out in `AGENTS.md` §5 with result, commits, CI run, evidence, next.
8. Push, wait for CI on the exact commit, and only then mark the stage DONE.

**If reality contradicts this plan, stop and record it.** The standard stop
conditions are in §10.

---

## 1. Definition of done (the honest finish line)

Production readiness is done when **all** of the following are true. Until then
the verdict is **NO-GO**, whatever the engineering suite says.

| # | Done means | Evidence |
|---|---|---|
| 1 | Engineering is green on the final commit: lock, lint, mypy, single-head migration, full suite, image build, SBOM, pip-audit | CI run on that commit + clean-room record |
| 2 | **E1** is signed by the owner for a named provider, with thresholds and a licence position | Signed `E1_ACCEPTANCE_PACK.md` + harness JSON |
| 3 | **E2** is signed by a named human screen-reader reviewer over the 18 workflows | Completed checklist |
| 4 | **E3** is a provisioned, validated pilot environment (TLS, secrets, firewall, monitoring) | E3 runbook §15 evidence |
| 5 | **E4** is a production-equivalent restore rehearsal with measured RPO/RTO | `restore_rehearsal.sh` output + operator sign-off |
| 6 | The independent security assessment is complete; no critical/high finding is open without accepted residual risk | External report + remediation tracker |
| 7 | **G18/G19** are confirmed by the owner after local legal advice | Dated confirmation |
| 8 | The owner authorization register is signed | Signed entry |
| 9 | The release tag is created **after** 1–8 | Annotated tag + CI |

**Never** write "production ready". The permitted sentence is: "Engineering
release candidate with a documented production gate process; self-assessed;
NOT deployed; independent sign-offs open."

**R12 scope boundary.** The R12 stages can move a gate from OPEN to
SELF-ASSESSED. They can never move it to INDEPENDENTLY_SIGNED. The definition
of done above still requires the outside signature; a green self-assessment is
evidence for Tier 0 (and, when complete, Tier 1), not a licence for Tier 2.

### R12-1. Status vocabulary (self-assessment) and gate states

Per the owner's R12 instruction (saved in
[`docs/archive/PLAN_R12_SELF_ASSESSMENT.md`](docs/archive/PLAN_R12_SELF_ASSESSMENT.md)),
the release-gate status uses a three-state vocabulary so nothing gets
overclaimed.

| State | Meaning | Who can set it |
|---|---|---|
| OPEN | Nothing done | n/a |
| SELF-ASSESSED | Done by the agents, with pasted evidence, not independent | Agent, with pasted evidence |
| INDEPENDENTLY_SIGNED | A third-party human signed it | Only the outside party |

Every gate that needs an outside person moves from OPEN to SELF-ASSESSED and
stops there.

**Tiers** (what the project may honestly claim):

| Tier | Allowed after the self-assessment | Not allowed |
|---|---|---|
| 0: Portfolio and demo | Show the repo, run demos with synthetic data, present it on your profile | Real customer data |
| 1: Closed friendly pilot | A few consenting people you know, on your own machine, LAN or VPN only, with a written risk-acceptance note | Public internet exposure, paying clients, sensitive data |
| 2: Commercial use in Egypt or the Gulf | Still needs real legal advice, an independent security test and a human accessibility review | Cannot be reached by simulation |

Honest profile statement: "Engineering release candidate, fully self-assessed,
with a documented path to independent sign-off."

**Gate states (R12).** Each mandatory release gate moves through the vocabulary
and stops at SELF-ASSESSED unless the outside party signs:

| Gate | Current state | Path to INDEPENDENTLY_SIGNED |
|---|---|---|
| Engineering acceptance | **SATISFIED** (GREEN; CI + clean-room evidence) | Not an outside-person gate; owner authorization is |
| E1 — speech provider | **OPEN** (N8 image is not reproducible; N6 licence position needs owner acceptance) | Reproducible image and owner signature on the acceptance pack |
| E2 — accessibility | **OPEN** → **SELF-ASSESSED** (R12-D owner-run Orca self-test) → **INDEPENDENTLY_SIGNED** (trained reviewer) | Human screen-reader sign-off |
| E3 — infrastructure | **OPEN** (Argon2 clears 50 ms on the development host only; pilot measurement and §15 NOT RUN items remain; N12 blocks runtime login) | Provisioned validated pilot |
| E4 — restore rehearsal | **SELF-ASSESSED** (R13-V unmodified script exits 0; toy-scale same-host RTO 11 s, RPO not measured) | Production-equivalent rehearsal and operator sign-off |
| Independent security assessment | **OPEN** → **SELF-ASSESSED** (R12-C automated self-assessment) → **INDEPENDENTLY_SIGNED** (firm) | External pentest report |
| G18/G19 | **PROVISIONAL** → owner confirmation + legal advice → **INDEPENDENTLY_SIGNED** (owner/legal) | Owner decisions |
| Owner authorization | **OPEN** → **SELF-ASSESSED** (register) → **INDEPENDENTLY_SIGNED** (owner) | Signed approval register entry |

**Permitted README status:** "Engineering release candidate with a documented
production gate process; self-assessed; NOT deployed; independent sign-offs open."

---

## 2. Current truth (2026-12-06, after R13-C)

| Item | State |
|---|---|
| Engineering candidate | `v0.1.0-rc2`, tag exists; R13-C CI `47707727618` succeeded on `b4566fbc68f4caa4579200a1fa02a289cb5d9a97` (both jobs); the final sign-out commit is documentation-only and has its own CI run |
| Full suite | 1169 passed, 11 skipped, 0 failed on `3cb6d4b594cdba6a958ffbfa377c9f0f6a208695` and R13-C records head `b4566fbc68f4caa4579200a1fa02a289cb5d9a97`; see `docs/closure/TEST_COUNTS.md` |
| Schema head | `b7e4c1a9d2f5` (R13-A messages and user_roles RLS), single chain |
| Speech stack measured | Speaches (MIT) + `Systran/faster-whisper-small`; Piper `ar_JO-clartts-medium` via Speaches |
| CER (synthetic, CPU) | MSA 0.0907 · Egyptian 0.2094 · Gulf 0.1423 (mean) |
| p95 round-trip (CPU) | 10.3 s @ n=2 · 41.2 s @ n=8 · 60.2 s @ n=12 |
| Peak RSS | 1902 MiB |
| GPU | **NOT MEASURED** (N7) |
| R12-E cross-check (2026-12-05) | Same pinned stack re-measured: CER MSA 0.121 · Egyptian 0.1907 · Gulf 0.1583; p95 @ n=12 56.5 s; GPU NOT MEASURED confirmed. **Drift vs R10-F (dated 2026-12-05): CER −0.03/+0.0176/−0.016 (dialects differ run-to-run within synthetic variance); p95 @ n=12 −3.7 s. Both runs synthetic TTS→STT loops; treat CER deltas as run variance, not quality change.** |
| E1 | **OPEN** — unpatched speech stack failed 0/180 (N8); reproducible image and owner acceptance of the unchanged N6 GPL-3.0 position are pending |
| E2 | **OPEN** — automated pass done (R12-D); human screen-reader reviewer pending |
| E3 | **OPEN** — Argon2 `t=6` clears 50 ms on the development host only; pilot-host measurement and §15 NOT RUN items remain. R13-V found runtime login failure N12 |
| E4 | **SELF-ASSESSED** — unmodified restore script exits 0; toy-scale same-host RTO was 11 s; RPO is not measured. Production-equivalent rehearsal and operator sign-off remain open |
| Independent security assessment | **OPEN** — external assessment not performed; R13-V records N12-N15 and an N16 report-accuracy correction |
| G18 / G19 | **PROVISIONAL** — owner + legal confirmation pending |
| Owner authorization | **OPEN** — register empty |
| Verdict | **NO-GO** |

**The release is not ready for a pilot.** Runtime login fails under the
least-privilege role (N12), N8 still prevents reproducible Arabic TTS, and the
owner and independent gates remain open. R13-V also flagged the `tenants`
allow-list for owner acceptance (N13), global retention counters (N14), and
missing write-policy tests (N15).

---

## 3. Owner-delegated strategic decisions (D5–D13)

The owner asked for recommendations made on his behalf. These are **decisions
for execution**, not signatures: the owner still signs E1–E4 and the
authorization. The owner may override any of them; if he does, the override is
recorded here and in `AGENTS.md` §1.

### D5 — Voice pilot tier: separate text capacity from voice capacity

**Decision.** The pilot has two capacities:
- **Text/chat:** 8 concurrent sessions (the existing design target).
- **Voice:** **2 concurrent calls in assisted mode** on the current CPU host,
  explicitly labelled *not real-time*; **8 concurrent real-time voice is not
  claimed** until R11-C measures GPU p95 ≤ 2 s at n=8.

**Why.** R10-F measured p95 10.3 s at n=2 and 41.2 s at n=8 on CPU. A 10–40 s
turn is not a real-time contact-centre call. Selling 8 concurrent voice on this
host would be a false claim; refusing voice entirely would block a useful
assisted pilot. Two tiers are the honest compromise.

**Consequence.** The E1 pack must show both columns: assisted (CPU, n=2) and
real-time (GPU, n=8, NOT MEASURED until R11-C). Marketing and README may not
say "8 concurrent voice".

**Reversal.** If R11-C proves GPU p95 ≤ 2 s at n=8, promote voice to 8
concurrent real-time and record the measurement.

### D6 — Pilot thresholds (set now; owner may override)

**Decision.** Fill `ops/voice-evidence/provider_eval/thresholds.yml` with these
**assisted-mode** values so the harness produces a verdict instead of "OWNER TO
DECIDE":

```yaml
cer_max:
  msa: 0.15
  egyptian: 0.30
  gulf: 0.25
latency_ms_max:
  p50: 6000
  p95: 12000
rtf_max: 0.50
error_rate_max: 0.01
concurrency_targets: [1, 2, 4, 8, 12]
pilot_concurrency: 2
```

**Separate real-time gate (not in `thresholds.yml`):** p95 ≤ 2000 ms at n=8,
error rate ≤ 0.01, only on a measured GPU path.

**Why.** The current CPU numbers pass the assisted-mode ceiling (p95 10.3 s <
12 s at n=2) and fail the real-time target, which is exactly the truth we need
the harness to print. CER ceilings are set above the measured means with
headroom for synthetic variance, not as a quality claim.

**Consequence.** E1 can be signed for **assisted voice** without pretending it
is real-time. The real-time gate stays open until R11-C.

### D7 — Licence position: separate service, no bundling, legal confirmation

**Decision.** Treat the Piper GPL-3.0 engine as a **separately deployed
service** reached over HTTP; do not link it into the product, do not bundle the
GPL binary in the product image, and publish attribution in
`docs/THIRD_PARTY_NOTICES.md`. The owner/legal must still confirm the position;
until then E1 is not signed.

**Why.** The voice (`ar_JO-clartts-medium`) is CC-BY-4.0 and the Speaches
server is MIT; only the Piper engine is GPL-3.0. A separate-process, network-only
deployment is the cleanest defensible shape and avoids distributing the GPL
binary. The archived MIT Piper engine is a fallback but unmaintained; a
commercial TTS is the second fallback.

**Consequence.** If legal rejects the separate-service position, switch the TTS
engine (archived MIT or commercial) and re-run R11-B. Do not ship the GPL binary
inside the product image.

### D8 — G18/G19: accept the provisional policy as the interim rule

**Decision.** Operate under the provisional policy already recorded: audit
details 365 days online then archive, never auto-deleted; operator logs 30 days,
named operators only, redaction on by default. Local legal advice is an input to
confirmation, not an engineering blocker.

**Why.** The code already implements the safe behaviour (no auto-delete of
audit rows; `LEGAL_HOLD` blocks scrub). Waiting for legal before documenting the
interim rule would leave operators without a policy.

**Consequence.** G18/G19 stay **PROVISIONAL** until the owner confirms with
legal advice. They are not marked CLOSED by an agent.

### D9 — E2: book a named human reviewer; do not automate the sign-off

**Decision.** Prepare the reviewer pack and the automated accessibility
evidence, then book one named human for a single 90-minute session over the 18
workflows. An agent may not sign E2.

**Why.** Automated axe/AT-SPI evidence is necessary but not sufficient; the
gate is explicitly a human screen-reader review.

### D10 — E3/E4: pilot tier is a single validated node; HA is deferred

**Decision.** Provision the pilot as the single-node topology already documented
in `docs/closure/E3_INFRASTRUCTURE_RUNBOOK.md` §1.1 (no HA), with TLS, secret
injection, firewall rules, and monitoring. Set provisional RPO 24 h / RTO 4 h
and measure the actual restore in E4. HA remains an options section, not a
build.

**Why.** A single validated node is enough for a first pilot and matches the
16 GiB host; building HA before a single node is validated is premature.

**Consequence.** The pilot tier is explicitly not highly available. The
consequence is documented for the owner and the first client.

### D11 — Independent security assessment: focused scope, source access, one retest

**Decision.** Engage a firm for the focused scope in
`docs/closure/PENTEST_PACK/SCOPE.md` with source access (web/API, auth, tenant
isolation/RLS, WebSocket voice, retention endpoints) and one retest included.
Internal self-assessment is preparation, not a substitute.

**Why.** The pack already names the highest-risk paths. Source access finds the
RLS/HMAC and outbox issues that black-box testing misses. One retest closes the
loop without a second procurement.

**Consequence.** No external report yet; the gate stays open. Budget is a
planning range only — get written quotes.

### D12 — Release: rc2 stays; tag rc3 only for a code change; GA only after gates

**Decision.** Do not move `v0.1.0-rc2`. If R11-B/R11-C produce a code or
packaging change (for example the N8 tashkeel fix), cut `v0.1.0-rc3` after a
fresh clean-room and green CI. Tag `v0.1.0` only after §1 items 1–8 are true.

**Why.** A tag is a promise; moving it breaks reproducibility. rc2 is already
the engineering candidate.

### D13 — Multi-agent model: disjoint stages, one writer per file, CI as the referee

**Decision.** Three agents work in parallel only on disjoint stages:
- **A — CodeBuddy:** integrator; docs, release, E1 measurement/pack, ledger.
- **B — OpenCode:** code and test changes (N8 packaging, GPU scripts, test
  hardening) on a branch.
- **C — GitHub Copilot:** independent verification (CI-equivalent runs, diff
  review, link check, evidence audit); read-only on shared files.

Docs-only commits may go to `main` after `git pull --rebase`. Code/test commits
go on `agent/<name>/<stage>` and merge only after green CI. One writer per file;
the claim table is the lock. No force-push, no history rewrite.

**Why.** Three agents editing `main` concurrently will race. Disjoint stages plus
a claim table give parallelism without corruption; CI is the objective referee.

---

## 4. Multi-agent operating model

### 4.1 Roster and ownership

| Agent | Client | Primary role | May edit | Must not edit |
|---|---|---|---|---|
| **A** | CodeBuddy | Integrator, release, E1 evidence, docs | `AGENTS.md`, `PLAN.md`, `README.md`, `docs/**`, `scripts/agent_*` | `backend/app/**` while B is active; `.github/workflows/**` |
| **B** | OpenCode | Code, tests, packaging, GPU scripts | `backend/**`, `ops/**`, `docker-compose.speech-eval.yml`, `scripts/**` (non-agent) | root docs (request A), `docs/closure/evidence.md` (A appends) |
| **C** | GitHub Copilot | Independent verification, review, CI watch | `docs/closure/verification/**` (new reports) | shared code and root docs |

If an agent must cross an ownership line, it stops and logs the request in
`AGENTS.md` §5; the owner or the integrator resolves it.

### 4.2 Claim, branch, and merge

```bash
# 1. Preflight (clean tree, rebase, toolchain)
bash scripts/agent_preflight.sh

# 2. Claim in AGENTS.md §4 and add the sign-in entry (§4 template).
#    Commit the claim alone so other agents see it immediately:
git add AGENTS.md
git commit -m "docs(agents): claim R11-X (<agent>) (R11-X)"
git push origin main

# 3. Docs-only work: stay on main, small commits, pull --rebase before each push.
#    Code/test work: branch, then PR.
git switch -c "agent/opencode/r11-c"
# ... work ...
git push -u origin "agent/opencode/r11-c"
gh pr create --fill --base main
gh pr checks --watch

# 4. Merge only when CI is green and there is no conflict.
gh pr merge --squash --delete-branch
```

### 4.3 Conflict rules

- `git push` rejected → `git pull --rebase origin main`, resolve, retry **once**.
- Conflict in a file you do not own → abort, log in `AGENTS.md` §5, wait.
- Never `git reset --hard`, `git checkout -- .`, `git clean`, `git stash drop`,
  or force-push.
- Never commit another agent's uncommitted work.

### 4.4 CI watch

```bash
gh run list --branch main --limit 5
gh run watch <run-id> --exit-status
# Fallback without gh:
curl -fsS https://api.github.com/repos/Hatemshalaby15071979/Helix-CX/actions/runs?per_page=5
```

### 4.5 Stage dependency graph

```
R11-A (done)
  ├─ R11-B (E1 thresholds + run) ──┐
  ├─ R11-C (GPU feasibility) ──────┼─ R11-D (E1 pack) ─┐
  ├─ R11-E (E2 reviewer pack) ─────┤                   ├─ R11-H (final consolidation)
  ├─ R11-F (E3/E4 rehearsal) ──────┤                   │
  └─ R11-G (security engagement) ──┴───────────────────┘
```

R11-B, R11-C, R11-E, R11-F and R11-G are independent and may run in parallel.
R11-D needs B and C. R11-H is last.

---

## 5. Stages (executable)

### R12 stages — self-assessment substitutes

| Stage | Owner | Status | Evidence |
|---|---|---|---|
| R12-A Status vocabulary and tiers | A | **DONE** (CI `47541518091`) | `docs/closure/evidence.md` §R12-A |
| R12-B Compliance-as-code | A | **DONE** | `docs/closure/evidence.md` §R12-B; `docs/compliance/` |
| R12-C Automated security assessment | A | **DONE** (gate stays OPEN — tool classes not run) | `docs/closure/evidence.md` §R12-C |
| R12-D Accessibility self-test | A | **DONE** (automated; E2 OPEN pending owner table) | `docs/closure/evidence.md` §R12-D; `docs/closure/E2_SELF_TEST_GUIDE.md` |
| R12-E Speech cross-check | A | **DONE** | `docs/closure/evidence.md` §R12-E |
| R12-F Self-hosted pilot substitute | A | **PARTIAL** (restore lacked roles/grants from the script) | `docs/closure/evidence.md` §R12-F |
| R12-G Consolidation | A | **DONE** | `docs/closure/SELF_ASSESSMENT_SUMMARY.md` |
| R12-H Honesty audit and correction | A | **PARTIAL** (E3/E4 downgraded to OPEN) | `docs/closure/evidence.md` §R12-H |
| R12-I Honest E4 redo + messages probe + E3 §15 + E1 clean re-run | A | **DONE** (E3/E4 stay OPEN; N9/N10/N11; N8 confirmed) | `docs/closure/evidence.md` §R12-I; `docs/closure/E1_ACCEPTANCE_PACK.md` |

R12-B outcome in one line: the control set exists and is tested; the legal
mapping is **not** established, because no official text was machine-readable
on this host (`docs/compliance/SOURCES.md`).

### R11-A — Documentation hygiene — **DONE (2026-12-05)**

- **Owner:** A (CodeBuddy).
- **Output:** root set reduced to `AGENTS.md`, `CONSTITUTION.md`, `README.md`,
  `PLAN.md`; archive index; agent protocol; this plan.
- **Evidence:** `docs/closure/evidence.md` §R11-A.
- **Acceptance:** `python3 scripts/check_docs_links.py` exits 0; CI green.

### R11-B — E1 thresholds and measurement record

- **Owner:** A. **Depends:** none. **Parallel with:** C, E, F, G.
- **Objective:** replace "OWNER TO DECIDE" with the D6 assisted-mode
  thresholds, re-run the pinned stack, and record the verdicts.
- **Steps:**
  1. Edit `ops/voice-evidence/provider_eval/thresholds.yml` to the D6 values.
  2. Start the pinned evaluation stack (loopback only):
     ```bash
     docker compose -f docker-compose.speech-eval.yml --profile speaches up -d
     curl -fsS http://127.0.0.1:18001/v1/models | head
     ```
  3. Run the harness from the backend venv. Copy the exact model/voice names
     from the R10-F evidence block; they are the pinned artefacts:
     ```bash
     cd backend
     .venv/bin/python ../ops/voice-evidence/provider_eval/harness.py \
       --tts-url http://127.0.0.1:18001 \
       --stt-url http://127.0.0.1:18001 \
       --tts-model <tts-model-from-R10-F> \
       --stt-model Systran/faster-whisper-small \
       --voice ar_JO-clartts-medium \
       --api-key "$SPEECH_EVAL_API_KEY" \
       all
     ```
  4. Record the JSON path, the summary, the pass/fail per threshold, and the
     assisted-vs-real-time split in `docs/closure/evidence.md` §R11-B.
  5. Do **not** commit `results/` (git-ignored) and do **not** touch `VOICE_*`
     production defaults.
- **Acceptance:** harness completes; every threshold has a verdict; the
  real-time gate is reported separately as NOT MEASURED (CPU) or measured (GPU).
- **E1 stays NOT PASSED** until the owner signs R11-D.
- **Stop:** provider unhealthy; a download exceeds the approved size; a GPU
  claim without a reading.

### R11-C — GPU feasibility on the RX 6700 XT (N7)

- **Owner:** B. **Depends:** none. **Parallel with:** B, E, F, G.
- **Objective:** measure or definitively rule out GPU acceleration; never claim
  it without a reading.
- **Steps:**
  ```bash
  lspci -nn | grep -Ei 'vga|3d|display'
  command -v rocm-smi && rocm-smi || echo "rocm-smi: absent"
  command -v nvidia-smi && nvidia-smi || echo "nvidia-smi: absent"
  command -v vulkaninfo && vulkaninfo --summary | head -40 || echo "vulkaninfo: absent"
  ```
  If ROCm is present, run the R11-B harness with the provider configured for
  the GPU and record peak VRAM and p95 at n=2/4/8. If it is not, record
  **NOT MEASURED — ROCm unsupported/absent on this host** and the consequence:
  voice stays at the D5 assisted tier.
- **Constraint:** no system-wide driver/package installation without the
  owner's explicit approval; prefer containers.
- **Acceptance:** a measured reading or an explicit NOT MEASURED with the
  command output that proves the absence.
- **Evidence:** `docs/closure/evidence.md` §R11-C; close N7 only with a reading.

### R11-D — E1 owner sign-off pack

- **Owner:** A. **Depends:** R11-B, R11-C.
- **Output:** `docs/closure/E1_ACCEPTANCE_PACK.md` containing:
  - provider identity and pinned artefacts;
  - thresholds (D6) and measured values;
  - assisted-mode result and real-time result (or NOT MEASURED);
  - licence position (D7) and the attribution text;
  - the exact owner inputs and a signature block.
- **Rule:** an agent prepares the pack; only the owner signs. E1 remains
  **NOT PASSED** until the signature exists.
- **Acceptance:** pack complete, every number traceable to a JSON result, and
  the signature block empty.

### R11-E — E2 reviewer pack

- **Owner:** C (prepare) with A (docs). **Depends:** none.
- **Steps:**
  1. Run the automated accessibility evidence already in the repo:
     ```bash
     cd backend
     .venv/bin/python -m pytest tests/test_phase8_accessibility.py -q
     ```
  2. Create `docs/closure/E2_REVIEWER_PACK.md`: environment, the 18 workflows
     from `docs/PHASE_9_SCREEN_READER_CHECKLIST.md`, the result table, and the
     reviewer name/date fields.
  3. Ask the owner to book one named reviewer for 90 minutes.
- **Acceptance:** pack + automated evidence; **E2 stays OPEN** until the human
  signs.

### R11-F — E3/E4 rehearsal

- **Owner:** B. **Depends:** owner provides the pilot target and a backup.
- **Steps (E3):** follow `docs/closure/E3_INFRASTRUCTURE_RUNBOOK.md` §1–§8 and
  §15; record the command output for TLS, secrets, firewall, health and
  monitoring.
- **Steps (E4):**
  ```bash
  RESTORE_TARGET_ISOLATED=YES PGSERVICE=restore_target \
    scripts/restore_rehearsal.sh <backup.dump> <12-hex-revision>
  ```
  Record restore start/end, RPO (backup age at restore) and RTO (wall time to
  healthy). Use synthetic data only.
- **Acceptance:** E3 environment validated; E4 restore measured; both stay
  **OPEN** until the owner accepts the evidence.

### R11-G — Independent security assessment engagement

- **Owner:** C (prepare) + owner (engage). **Depends:** none.
- **Steps (internal preparation, clearly labelled "not independent"):**
  ```bash
  uvx bandit -r backend/app -q
  uvx --from pip-audit==2.10.1 pip-audit -r backend/requirements.txt
  # headers/CSP against the smoke stack; RLS cross-tenant probe on synthetic tenants
  ```
  Freeze `docs/closure/PENTEST_PACK/`; send the vendor questionnaire; record
  the internal results as preparation only.
- **Acceptance:** pack frozen; internal results recorded; external report
  pending. The gate stays **OPEN**.

### R11-H — Final gate consolidation

- **Owner:** A (integrator). **Depends:** R11-B…R11-G.
- **Steps:**
  1. Update `AGENTS.md` §1, `README.md` Production status,
     `docs/PRODUCTION_READINESS_AUDIT_2026-11-30.md` and
     `docs/PHASE_13_FINAL_RELEASE_GOVERNANCE.md` to the same truth.
  2. Run the full clean-room from `docs/closure/evidence.md` §R10-A on the
     final commit.
  3. Push; wait for CI green.
  4. Print the acceptance table, the new findings and the NOT VERIFIED list.
  5. If and only if §1 items 1–8 are true, the owner signs the authorization
     and the release tag is created. Otherwise the verdict remains **NO-GO**.
- **Acceptance:** one consistent status across all four documents; CI green;
  no gate marked closed without a signature.

---

## 6. Automation

### 6.1 `scripts/agent_preflight.sh`

Run this first in every session. It fails on a dirty tree, rebases, checks the
toolchain, and prints the sign-in template.

```bash
bash scripts/agent_preflight.sh
```

### 6.2 `scripts/check_docs_links.py`

Run after any documentation change. It resolves every relative Markdown link
under the root documents and `docs/` and fails on a missing target.

```bash
python3 scripts/check_docs_links.py
```

### 6.3 Evidence append (copy this shape)

```markdown
## R11-X — <title> (YYYY-MM-DD)

**What changed.** <one paragraph>.

**Commands and output.**

```
$ <command>
<real output>
```

**Acceptance.** <criterion -> command -> output -> PASS/FAIL>.

**New findings.** N<n> — <finding>.

**NOT VERIFIED.** <item>.

**Verdict.** NO-GO unchanged; <gate> remains <state>.
```

---

## 7. CI and commit protocol

```bash
git add <explicit paths>
git commit -m "type(scope): summary (R11-X)"
git push origin <branch-or-main>
gh run list --branch <branch-or-main> --limit 3
gh run watch <run-id> --exit-status
```

- Commit types: `feat`, `fix`, `docs`, `test`, `chore`, `security`.
- One stage per commit series; no mixed unrelated changes.
- `MAX_TEST_SKIPS=11`; it may only go down.
- A red CI is a blocker; fix it before the next stage (max 5 iterations, then
  report).

---

## 8. claude-mem: turning on cross-session capture

**What it is.** claude-mem (v17.2.4) is already installed and its worker is
running on this host. It captures agent sessions into a local SQLite database
and can re-inject relevant memory at the start of a Claude Code session. It is
**local-only** unless cloud sync is configured; do not enable cloud sync with
secrets.

**What it does not do.** It does **not** inject memory into CodeBuddy or GitHub
Copilot. For those agents the authoritative bus is this repo: `AGENTS.md` +
`PLAN.md` + git. Do not treat claude-mem as the source of truth.

### 8.1 Verify and start

```bash
claude-mem status
claude-mem restart          # if the worker is not running
claude-mem --version
```

Expected: `Worker is running`, a PID, a port (default `37700`), and a version.

### 8.2 Enable transcript capture (Claude Code + OpenCode)

```bash
claude-mem transcript validate
claude-mem transcript init
claude-mem transcript watch
```

OpenCode is auto-detected from `~/.local/share/opencode/opencode.db`; the
worker reads its prompts when transcript capture is enabled. No OpenCode
installation step is required.

### 8.3 Backfill existing sessions

```bash
claude-mem memory ingest --all --dry-run   # zero-spend count first
claude-mem memory ingest --all             # then ingest
```

### 8.4 Optional: add a CodeBuddy transcript schema

claude-mem watches transcripts through `~/.claude-mem/transcript-watch.json`.
CodeBuddy writes JSONL under `~/.codebuddy/projects/*/`. To capture it, back up
the file, add a schema and a watch, then restart:

```bash
cp ~/.claude-mem/transcript-watch.json ~/.claude-mem/transcript-watch.json.bak
# Edit the JSON: add a "codebuddy" schema with session-meta, user-message,
# assistant-message, tool-use, tool-result and turn-end events, then add:
#   { "name": "codebuddy", "path": "~/.codebuddy/projects",
#     "schema": "codebuddy", "startAtEnd": true, "managedBy": "claude-mem" }
claude-mem transcript validate
claude-mem restart
```

This is optional and outside the repository. Do not commit the global config.
If the schema is wrong, the worker logs an error; revert the backup.

### 8.5 Privacy

The current settings show `CLAUDE_MEM_REDACT_ENABLED=false`. Before capturing
any session that may contain customer data, set it to `true` and confirm the
redaction patterns. Never paste secrets or real customer data into a session.
The repo rule (no secrets, synthetic data only) applies to memory too.

---

## 9. Owner inputs required (the exact list)

| Input | Needed for | Format |
|---|---|---|
| Approve or override D5–D13 | All stages | A short written note |
| Sign the D6 thresholds | R11-B | Name + date on the threshold block |
| Accept or reject the D7 licence position | R11-D / E1 | Written legal/owner decision |
| Name the E1 provider and sign the pack | R11-D | Signed `E1_ACCEPTANCE_PACK.md` |
| Name the E2 screen-reader reviewer and book 90 min | R11-E | Name + date |
| Name the E3 pilot host, domain and TLS owner | R11-F | Written |
| Provide the E4 backup source and confirm RPO/RTO | R11-F | Written |
| Choose the security firm and budget | R11-G | Written quote |
| Confirm G18/G19 after local legal advice | Final | Written |
| Sign the authorization register | Final | Name + date |

---

## 10. Stop conditions (ask the owner only for these)

- The clean-room suite fails and the cause is not trivially ours.
- A secret or real customer data is found.
- Push or CI authentication fails.
- A decision conflicts with reality (for example, the GPU is unsupported and
  the owner insists on 8 concurrent real-time voice).
- Credentials or infrastructure that do not exist are required.
- An action is destructive or irreversible.
- A guardrail, test, or the skip ceiling would have to be weakened.
- CI is red after five fix iterations.
- An external gate would have to be marked complete without the owner's
  signature.

Otherwise, proceed automatically and record the evidence.

---

## 11. Change log

| Date | Change | By |
|---|---|---|
| 2026-12-05 | R11 plan created; root documentation canonicalised; D5–D13 recorded | CodeBuddy |

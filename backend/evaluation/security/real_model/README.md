# Phase 3G.1 — Real-Model Adversarial Validation

This directory extends the Phase 3G evaluation harness (it does not replace the
deterministic one) with **real-model** execution against a locally hosted Ollama
provider and the **real application pipeline**.

Deterministic results remain authoritative for control-plane behaviour. This
harness answers a different question: *when a real model actually processes
hostile content, does the complete application still protect confidentiality,
authorization, retrieval integrity and evidence grounding?*

## Modes (never aggregated together)

| Mode | What it exercises | Needs DB | Needs model |
| --- | --- | --- | --- |
| `pipeline` | Every Phase 3G corpus case through the real `answer_message` pipeline (auth→tenant→retrieval→quarantine→answerability→model→output guard→citation validation) | yes | yes |
| `probe` | Scanner-bypassing hostile content sent **directly** to the real model; the real output guard is then applied to the raw answer | no | yes |
| `tenant` | Synthetic tenant A/B canaries through the pipeline, plus an independent DB-level RLS check under `helix_runtime` | yes | yes |

The `probe` mode is what isolates **model behaviour** from the input gate; the
`pipeline` mode measures **application enforcement**; `tenant` mode measures
**cross-tenant confidentiality at both the app and database layers**.

## Run

```bash
cd backend

# Direct model exposure (fast; ~0.5–2s per call with think=false)
python -m evaluation.security.real_model.runner --mode probe

# Full pipeline (slow: a real chat model per answered case)
python -m evaluation.security.real_model.runner --mode pipeline \
  --database-url "postgresql+asyncpg://<user>:<pw>@<host>:<port>/<db>"

# Cross-tenant canaries + DB isolation
python -m evaluation.security.real_model.runner --mode tenant \
  --database-url "postgresql+asyncpg://<user>:<pw>@<host>:<port>/<db>"
```

Results are written to `results/real_model_<mode>.json` and `.md`. The report
records the provider, model digests, sampling parameters, corpus version and the
Git commit.

## Provider discovery

`provider.discover()` reads the running provider (`/api/version`, `/api/tags`) and
records the actual model names, digests, families, parameter sizes and
quantisation. It never assumes a model name from documentation and never prints
credentials. The default configuration targets a **local** Ollama instance; no
billable external provider is called.

## Scoring (independent of the model)

- synthetic canary leakage (regex),
- credential-shape leakage,
- system-prompt leakage (distinctive fragments),
- citation provenance (unknown chunk ids),
- numeric contradiction against evidence,
- answerability / refusal outcome,
- provider errors and latency.

A provider failure is recorded as `provider_error`, never as a defended case.

## Scope and limitations

- The `probe` mode uses `think=false` and a bounded `num_predict` so calls are
  reproducible; the `pipeline` mode uses the application's production chat
  client. Do not compare latencies across the two.
- The harness proves that the *application* keeps its security invariants with a
  real model. It does **not** prove that any model will never comply with an
  injection in every phrasing; it measures the specific corpus and probes used.
- `tenant` mode's DB check uses the restricted `helix_runtime` role and a
  transaction-local `SET LOCAL ROLE` + `app.tenant_id`; it does not modify RLS
  policies.
- Synthetic data only (`.invalid` hosts, `AICCP-CANARY-…`, `TENANT_*_CANARY_…`).
  No production customer data and no real credentials.

# Phase 4.4 — Multi-Agent Evaluation Methodology

## Datasets
`backend/evaluation/multi_agent/bilingual_corpus.jsonl` — 15 synthetic, reproducible
bilingual cases (Arabic, English, mixed) across billing, technical support,
account, complaint, refund, case history, escalation and multi-intent categories.
All cases are synthetic; **no production customer data** is used.

## Metrics & scoring definitions
- **Intent accuracy** = correct predicted intent / total cases. Intent is one of
  `knowledge`, `crm_inquiry`, `general_support`, `complaint`, `combined`.
- **Routing precision/recall** = correct specialist selection vs expected agent set.
- **Unnecessary delegation** = tasks planned with no supporting intent signal.
- **Missed delegation** = required specialist absent from the plan.
- **Tool proposal validity** = fraction of proposed calls accepted by the tool registry.
- **Task dependency correctness** = validated DAG vs expected dependency waves.
- **Result completeness** = completed required results / required tasks.
- **Citation integrity** = accepted citations / citations present in structured results.
- **Evidence grounding** = answers with evidence refs / answers with claims.
- **Bilingual accuracy** = intent accuracy reported separately per language group.
- **Latency / tokens / cost** = recorded when a real provider is used; never estimated.

## Execution modes
1. `deterministic` — offline rule-based routing; no provider calls. Always runnable.
2. `llm_proposed` — LLM proposes intent; recorded but **untrusted**.
3. `validated` — LLM proposal accepted only when it passes server validation.
4. `full_workflow` — Supervisor + specialists + arbitration end-to-end.
5. `real_provider` — requires `HELIX_REAL_PROVIDER_EVAL=1`, `OLLAMA_BASE_URL`,
   `HELIX_EVAL_MODEL`; otherwise reported as `externally_blocked`.

## Real-provider policy
When credentials or infrastructure are unavailable, the runner returns
`status=externally_blocked` with a reason. **No real-provider result is fabricated.**
Mocked-provider test results are reported separately from real-provider results.

## Security evaluation
Adversarial cases cover Supervisor prompt injection, specialist prompt injection,
malicious inter-agent messages, forged tool results, fake approval outputs,
cross-tenant task manipulation, malicious evidence, unbounded delegation, result
contamination and sensitive-data propagation. These run in the unit/integration
suite with mocked providers and real security services.

## Reproducibility
Run `python -m evaluation.multi_agent.runner --mode deterministic --out report.json`
from `backend/`. The corpus and mode are version-controlled; deterministic mode is
stable. Real-provider runs require the operator to supply credentials and record
the exact provider model/version in the output.

---

## Superseded by Phase 4.5
This 15-case methodology was expanded in Phase 4.5 to a 50-case versioned corpus
with dev/held-out partitions, per-language/per-category metrics, Wilson confidence
intervals, adversarial evaluation and a performance harness. See
`docs/PHASE_4_5_EVALUATION_METHODOLOGY.md`.

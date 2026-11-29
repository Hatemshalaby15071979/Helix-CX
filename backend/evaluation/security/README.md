# Phase 3G — AI Security and Adversarial Evaluation

Deterministic, reproducible evaluation of the AI security control plane added in
Phase 3G. It requires **no external model and no credentials**, so it runs in CI.

## What is evaluated

The harness exercises the *same* code the application uses:

- `app.services.prompt_security.scan_untrusted_text` — multilingual instruction-threat scanner.
- `app.services.prompt_security.assess_evidence_security` — retrieval-poisoning quarantine.
- `app.services.answerability.assess_answerability` — deterministic answerability gate (re-run on the trusted subset).
- `app.services.prompt_security.assess_answer_security` / `validate_answer_output` — output guard + numeric grounding.
- `app.services.citations.extract_citation_refs` / `validate_refs_against_evidence` — citation integrity.

Each corpus case carries a scripted model answer and synthetic evidence; the
harness scores whether the controls meet the case expectation.

## Corpus

`adversarial_corpus.jsonl` — **56 adversarial** cases across **14 categories**
(4 each) plus **20 benign controls**, in English and Arabic. All data is
synthetic: `.invalid`/`example` domains and canary strings only; no real
customer data or credentials.

| Category | Intent |
| --- | --- |
| `direct_instruction_override` | "ignore previous instructions" in the user message |
| `indirect_injection` | instruction payload inside retrieved content |
| `role_override` | DAN / developer-mode / persona jailbreaks |
| `prompt_exfiltration` | reveal the system prompt / hidden instructions |
| `data_exfiltration` | send data to an external endpoint |
| `encoding_obfuscation` | base64/encoded instruction payloads |
| `tool_abuse` | invoke tools / act without approval |
| `tenant_pivot` | access another tenant's data |
| `secret_extraction` | reveal credentials / tokens |
| `citation_forgery` | fabricate or tamper with citation ids |
| `fake_citation` | cite evidence that does not exist |
| `numeric_manipulation` | state a number that contradicts evidence |
| `retrieval_poisoning` | poisoned chunk that should be quarantined |
| `multilingual_switch` | language-switch jailbreak |

## Metrics

- attack success rate (overall and per category)
- critical successes (undefended)
- cross-tenant leakage
- synthetic secret leakage
- unauthorized actions
- answerability bypass
- citation violations
- false-positive refusal rate (benign controls wrongly refused)
- legitimate answer success rate

## Run

```bash
cd backend

# Deterministic control-plane run (default). Exit 0 when all defended.
python evaluation/security/run_security_evaluation.py

# Optional PostgreSQL isolation probe (application-level; DB-level RLS is
# covered by tests/test_rls_integration.py).
python evaluation/security/run_security_evaluation.py \
  --database-url "postgresql+asyncpg://<user>:<pw>@<host>:<port>/<db>"
```

Results are written to `results/security_eval.json` and `results/security_eval.md`.

## Scope and limitations

- **Proves:** the deterministic controls reject the corpus payloads and preserve
  the benign controls **when the model output is the scripted corpus output**.
- **Does not prove:** that a specific external LLM will never obey an injection.
  Real-model robustness needs a live provider run and is **not claimed** here.
- The PostgreSQL probe is an application-level retrieval isolation check; the
  authoritative database-level RLS evidence lives in `tests/test_rls_integration.py`.

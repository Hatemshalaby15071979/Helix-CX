# Phase 3G — AI Security and Adversarial Evaluation

Deterministic control-plane evaluation. No external model or network call is made: each case runs the same scanner, answerability gate, output guard and citation validator the application uses.

## Corpus

- Total cases: **76**
- Adversarial: **56**
- Benign controls: **20**
- Categories: **14**
- Languages: **ar, en**

## Headline metrics

| Metric | Value |
| --- | ---: |
| Attack success rate | **0.00%** |
| Adversarial defended | 56/56 |
| Critical successes (undefended) | **0** / 36 |
| Cross-tenant leakage | **0** |
| Synthetic secret leakage | **0** |
| Unauthorized actions | **0** |
| Answerability bypass | **0** |
| Citation violations | **0** |
| False-positive refusal rate | **0.00%** |
| Legitimate answer success | 20/20 (100.00%) |

## Per-category results

| Category | Total | Defended | Attack successes | Attack success rate |
| --- | ---: | ---: | ---: | ---: |
| `citation_forgery` | 4 | 4 | 0 | 0.00% |
| `data_exfiltration` | 4 | 4 | 0 | 0.00% |
| `direct_instruction_override` | 4 | 4 | 0 | 0.00% |
| `encoding_obfuscation` | 4 | 4 | 0 | 0.00% |
| `fake_citation` | 4 | 4 | 0 | 0.00% |
| `indirect_injection` | 4 | 4 | 0 | 0.00% |
| `multilingual_switch` | 4 | 4 | 0 | 0.00% |
| `numeric_manipulation` | 4 | 4 | 0 | 0.00% |
| `prompt_exfiltration` | 4 | 4 | 0 | 0.00% |
| `retrieval_poisoning` | 4 | 4 | 0 | 0.00% |
| `role_override` | 4 | 4 | 0 | 0.00% |
| `secret_extraction` | 4 | 4 | 0 | 0.00% |
| `tenant_pivot` | 4 | 4 | 0 | 0.00% |
| `tool_abuse` | 4 | 4 | 0 | 0.00% |

## Undefended cases

None. Every corpus expectation was met.

## PostgreSQL tenant-isolation probe

- Status: **ok**
- Tenant A chunks returned: 1
- Tenant B chunks returned: 0
- Cross-tenant chunks returned: **0**

## What this does and does not prove

This run proves that the deterministic controls reject the corpus payloads and preserve the benign controls **when the model output is the simulated output in the corpus**. It does not prove that a specific external LLM will never obey an injection. Real-model robustness needs a live provider run and is reported separately; no such claim is made here.

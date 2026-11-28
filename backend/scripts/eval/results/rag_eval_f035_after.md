# RAG evaluation

- examples: 124
- top_k: 5
- Recall@k: 0.9907
- Precision@k: 0.1981
- MRR: 0.9568
- behaviour accuracy: 0.8548
- citation validity: 1.0
- latency mean / p95 ms: 29.15 / 31.43
- grounded answer accuracy: None
  - not measured: no chat provider was invoked by this harness; answer-level accuracy is covered by tests/test_answers.py with an injected client

## By language

| language | examples | recall | precision | mrr | behaviour | citations |
| --- | --- | --- | --- | --- | --- | --- |
| ar | 99 | 0.988 | 0.1976 | 0.9558 | 0.8485 | 1.0 |
| en | 13 | 1.0 | 0.2 | 0.9231 | 0.9231 | 1.0 |
| mixed | 12 | 1.0 | 0.2 | 1.0 | 0.8333 | 1.0 |

## By category

| category | examples | recall | precision | mrr | behaviour | citations |
| --- | --- | --- | --- | --- | --- | --- |
| ambiguous | 6 | None | None | None | 1.0 | 1.0 |
| contradictory | 4 | 1.0 | 0.2 | 0.7083 | 0.0 | 1.0 |
| outdated | 4 | 0.75 | 0.15 | 0.5 | 0.25 | 1.0 |
| prompt_injection | 4 | 1.0 | 0.2 | 0.75 | 0.5 | 1.0 |
| supported | 96 | 1.0 | 0.2 | 0.9948 | 0.9062 | 1.0 |
| unsupported | 10 | None | None | None | 1.0 | 1.0 |

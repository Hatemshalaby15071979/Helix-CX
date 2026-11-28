# RAG evaluation

- examples: 124
- top_k: 5
- Recall@k: 0.9259
- Precision@k: 0.1852
- MRR: 0.8716
- behaviour accuracy: 0.6774
- citation validity: 1.0
- latency mean / p95 ms: 29.93 / 33.92
- grounded answer accuracy: None
  - not measured: no chat provider was invoked by this harness; answer-level accuracy is covered by tests/test_answers.py with an injected client

## By language

| language | examples | recall | precision | mrr | behaviour | citations |
| --- | --- | --- | --- | --- | --- | --- |
| ar | 99 | 0.988 | 0.1976 | 0.9558 | 0.8485 | 1.0 |
| en | 13 | 0.4615 | 0.0923 | 0.2154 | 0.0 | 1.0 |
| mixed | 12 | 1.0 | 0.2 | 1.0 | 0.0 | 1.0 |

## By category

| category | examples | recall | precision | mrr | behaviour | citations |
| --- | --- | --- | --- | --- | --- | --- |
| ambiguous | 6 | None | None | None | 1.0 | 1.0 |
| contradictory | 4 | 1.0 | 0.2 | 0.7083 | 0.0 | 1.0 |
| outdated | 4 | 0.5 | 0.1 | 0.375 | 0.0 | 1.0 |
| prompt_injection | 4 | 1.0 | 0.2 | 0.75 | 0.5 | 1.0 |
| supported | 96 | 0.9375 | 0.1875 | 0.9042 | 0.6875 | 1.0 |
| unsupported | 10 | None | None | None | 1.0 | 1.0 |

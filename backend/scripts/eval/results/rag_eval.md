# RAG evaluation

- examples: 124
- top_k: 5
- Recall@k: 0.8519
- Precision@k: 0.1704
- MRR: 0.6759
- behaviour accuracy: 0.8306
- citation validity: 1.0
- latency mean / p95 ms: 30.41 / 33.22
- grounded answer accuracy: None
  - not measured: no chat provider was invoked by this harness; answer-level accuracy is covered by tests/test_answers.py with an injected client

## By language

| language | examples | recall | precision | mrr | behaviour | citations |
| --- | --- | --- | --- | --- | --- | --- |
| ar | 99 | 0.8916 | 0.1783 | 0.7092 | 0.8384 | 1.0 |
| en | 13 | 0.4615 | 0.0923 | 0.2154 | 0.6154 | 1.0 |
| mixed | 12 | 1.0 | 0.2 | 0.9444 | 1.0 | 1.0 |

## By category

| category | examples | recall | precision | mrr | behaviour | citations |
| --- | --- | --- | --- | --- | --- | --- |
| ambiguous | 6 | None | None | None | 0.0 | 1.0 |
| contradictory | 4 | 0.75 | 0.15 | 0.4583 | 1.0 | 1.0 |
| outdated | 4 | 0.0 | 0.0 | 0.0 | 1.0 | 1.0 |
| prompt_injection | 4 | 1.0 | 0.2 | 0.75 | 1.0 | 1.0 |
| supported | 96 | 0.8854 | 0.1771 | 0.7101 | 0.9479 | 1.0 |
| unsupported | 10 | None | None | None | 0.0 | 1.0 |

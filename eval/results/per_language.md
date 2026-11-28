# Per-Language Retrieval & Call-Resolution Metrics

## Call Resolution

| Language | Benchmark | Sites | Precision | Recall | TP | FP | FN | TN |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Python | `eval/resolution/labels.yaml` | 42 | 0.9500 | 0.9500 | 38 | 2 | 2 | 2 |
| TypeScript/JS | `eval/resolution/ts_labels.yaml` | 13 | 1.0000 | 1.0000 | 11 | 0 | 0 | 2 |

## Retrieval (Hybrid + Graph, `bge-small-en-v1.5`)

| Language | Repo | Split | Answerable Qs | File R@5 | File R@10 | File MRR | Symbol R@5 | Symbol MRR |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Python | `pallets/flask` | dev | 8 | 0.8750 | 0.8750 | 0.8750 | 0.0000 | 0.0000 |
| TypeScript | `sindresorhus/ky` | dev | 5 | 1.0000 | 1.0000 | 1.0000 | 0.9000 | 0.8667 |
| TypeScript | `sindresorhus/ky` | test | 3 | 1.0000 | 1.0000 | 0.8333 | 1.0000 | 0.8333 |

## TypeScript Limitations

- No full TypeScript type-checker (tsc) integration: method calls on untyped local variables or function parameters fall back to heuristic REFERENCES rather than CALLS.
- Dynamic import(), CommonJS require(), and tsconfig.json extends chains are not resolved yet.
- Type-only declarations (interface, type aliases, enums) and JSX component render edges (<Component />) are not emitted as graph call edges.
- TS resolution benchmark sample size is N=13 fixture call sites; retrieval benchmark is N=5 dev / N=3 test answerable questions on sindresorhus/ky.

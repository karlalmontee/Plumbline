# Eval Results: `vector` (flask @ `ab8149664182`)

- **Split:** `dev` (8 answerable, 2 unanswerable skipped)
- **Embedder:** fake:BAAI/bge-small-en-v1.5 (`fake`)
- **Chunks indexed:** 2136
- **Index time:** 3069.01 ms
- **Query latency:** p50=0.37 ms, p95=0.68 ms

| Config | Match | Recall@5 | Recall@10 | MRR |
| :--- | :--- | ---: | ---: | ---: |
| `vector` | file | 0.6250 | 0.7500 | 0.4097 |
| `vector` | symbol | 0.0000 | 0.0000 | 0.0000 |

| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |
| :--- | ---: | ---: | ---: | ---: |
| `flask-dev-01` | 0.0000 | 0.0000 | 0.0000 | - |
| `flask-dev-02` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-dev-03` | 0.0000 | 1.0000 | 0.1111 | 9 |
| `flask-dev-04` | 1.0000 | 1.0000 | 0.3333 | 3 |
| `flask-dev-05` | 0.0000 | 0.0000 | 0.0000 | - |
| `flask-dev-06` | 1.0000 | 1.0000 | 0.3333 | 3 |
| `flask-dev-07` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-08` | 1.0000 | 1.0000 | 1.0000 | 1 |

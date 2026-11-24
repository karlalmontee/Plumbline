# Eval Results: `naive` (flask @ `ab8149664182`)

- **Split:** `dev` (8 answerable, 2 unanswerable skipped)
- **Embedder:** fake:sentence-transformers/all-MiniLM-L6-v2 (`fake`)
- **Chunks indexed:** 990
- **Index time:** 7938.94 ms
- **Query latency:** p50=0.37 ms, p95=0.65 ms

| Config | Match | Recall@5 | Recall@10 | MRR |
| :--- | :--- | ---: | ---: | ---: |
| `naive` | file | 0.7500 | 0.7500 | 0.5250 |
| `naive` | symbol | 0.0000 | 0.0000 | 0.0000 |

| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |
| :--- | ---: | ---: | ---: | ---: |
| `flask-dev-01` | 0.0000 | 0.0000 | 0.0000 | - |
| `flask-dev-02` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-03` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-04` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-dev-05` | 0.0000 | 0.0000 | 0.0000 | - |
| `flask-dev-06` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-07` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-dev-08` | 1.0000 | 1.0000 | 0.2000 | 5 |

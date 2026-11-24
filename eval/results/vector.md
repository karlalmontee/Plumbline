# Eval Results: `vector` (flask @ `ab8149664182`)

- **Split:** `dev` (8 answerable, 2 unanswerable skipped)
- **Embedder:** BAAI/bge-small-en-v1.5 (`real`)
- **Chunks indexed:** 2136
- **Index time:** 1131.89 ms
- **Query latency:** p50=22.47 ms, p95=1655.45 ms

| Config | Match | Recall@5 | Recall@10 | MRR |
| :--- | :--- | ---: | ---: | ---: |
| `vector` | file | 1.0000 | 1.0000 | 0.7750 |
| `vector` | symbol | 0.0000 | 0.0000 | 0.0000 |

| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |
| :--- | ---: | ---: | ---: | ---: |
| `flask-dev-01` | 1.0000 | 1.0000 | 0.2000 | 5 |
| `flask-dev-02` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-03` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-04` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-dev-05` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-06` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-07` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-dev-08` | 1.0000 | 1.0000 | 1.0000 | 1 |

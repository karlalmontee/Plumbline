# Eval Results: `hybrid_graph` (flask @ `ab8149664182`)

- **Split:** `dev` (8 answerable, 2 unanswerable skipped)
- **Embedder:** fake:BAAI/bge-small-en-v1.5 (`fake`)
- **Chunks indexed:** 2136
- **Index time:** 4305.10 ms
- **Query latency:** p50=21.10 ms, p95=34.18 ms

| Config | Match | Recall@5 | Recall@10 | MRR |
| :--- | :--- | ---: | ---: | ---: |
| `hybrid_graph` | file | 0.8750 | 0.8750 | 0.8750 |
| `hybrid_graph` | symbol | 0.0000 | 0.0000 | 0.0000 |

| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |
| :--- | ---: | ---: | ---: | ---: |
| `flask-dev-01` | 0.0000 | 0.0000 | 0.0000 | - |
| `flask-dev-02` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-03` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-04` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-05` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-06` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-07` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-08` | 1.0000 | 1.0000 | 1.0000 | 1 |

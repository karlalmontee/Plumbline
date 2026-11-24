# Eval Results: `hybrid_graph_code` (flask @ `ab8149664182`)

- **Split:** `dev` (8 answerable, 2 unanswerable skipped)
- **Embedder:** microsoft/unixcoder-base (`real`)
- **Chunks indexed:** 2136
- **Index time:** 357657.33 ms
- **Query latency:** p50=57.29 ms, p95=65.51 ms

| Config | Match | Recall@5 | Recall@10 | MRR |
| :--- | :--- | ---: | ---: | ---: |
| `hybrid_graph_code` | file | 0.8750 | 0.8750 | 0.8125 |
| `hybrid_graph_code` | symbol | 0.0000 | 0.0000 | 0.0000 |

| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |
| :--- | ---: | ---: | ---: | ---: |
| `flask-dev-01` | 0.0000 | 0.0000 | 0.0000 | - |
| `flask-dev-02` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-dev-03` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-04` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-05` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-06` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-07` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-08` | 1.0000 | 1.0000 | 1.0000 | 1 |

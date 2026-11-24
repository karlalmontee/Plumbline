# Eval Results: `lexical` (flask @ `ab8149664182`)

- **Split:** `dev` (8 answerable, 2 unanswerable skipped)
- **Embedder:** none
- **Chunks indexed:** 2136
- **Index time:** 1775.74 ms
- **Query latency:** p50=6.22 ms, p95=15.86 ms

| Config | Match | Recall@5 | Recall@10 | MRR |
| :--- | :--- | ---: | ---: | ---: |
| `lexical` | file | 0.8750 | 1.0000 | 0.6823 |
| `lexical` | symbol | 0.0000 | 0.0000 | 0.0000 |

| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |
| :--- | ---: | ---: | ---: | ---: |
| `flask-dev-01` | 1.0000 | 1.0000 | 0.3333 | 3 |
| `flask-dev-02` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-03` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-dev-04` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-dev-05` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-06` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-dev-07` | 0.0000 | 1.0000 | 0.1250 | 8 |
| `flask-dev-08` | 1.0000 | 1.0000 | 1.0000 | 1 |

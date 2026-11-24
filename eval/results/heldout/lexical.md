# Eval Results: `lexical` (flask @ `ab8149664182`)

- **Split:** `test` (3 answerable, 2 unanswerable skipped)
- **Embedder:** none
- **Chunks indexed:** 2136
- **Index time:** 1037.69 ms
- **Query latency:** p50=4.01 ms, p95=4.30 ms

| Config | Match | Recall@5 | Recall@10 | MRR |
| :--- | :--- | ---: | ---: | ---: |
| `lexical` | file | 1.0000 | 1.0000 | 0.8333 |
| `lexical` | symbol | 0.0000 | 0.0000 | 0.0000 |

| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |
| :--- | ---: | ---: | ---: | ---: |
| `flask-test-01` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-test-02` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-test-03` | 1.0000 | 1.0000 | 1.0000 | 1 |

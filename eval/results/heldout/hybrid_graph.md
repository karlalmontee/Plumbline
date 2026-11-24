# Eval Results: `hybrid_graph` (flask @ `ab8149664182`)

- **Split:** `test` (3 answerable, 2 unanswerable skipped)
- **Embedder:** BAAI/bge-small-en-v1.5 (`real`)
- **Chunks indexed:** 2136
- **Index time:** 1815.10 ms
- **Query latency:** p50=30.10 ms, p95=31.05 ms

| Config | Match | Recall@5 | Recall@10 | MRR |
| :--- | :--- | ---: | ---: | ---: |
| `hybrid_graph` | file | 1.0000 | 1.0000 | 1.0000 |
| `hybrid_graph` | symbol | 0.0000 | 0.0000 | 0.0000 |

| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |
| :--- | ---: | ---: | ---: | ---: |
| `flask-test-01` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-test-02` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-test-03` | 1.0000 | 1.0000 | 1.0000 | 1 |

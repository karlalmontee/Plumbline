# Eval Results: `naive` (flask @ `ab8149664182`)

- **Split:** `test` (3 answerable, 2 unanswerable skipped)
- **Embedder:** sentence-transformers/all-MiniLM-L6-v2 (`real`)
- **Chunks indexed:** 990
- **Index time:** 333.15 ms
- **Query latency:** p50=9.33 ms, p95=9.75 ms

| Config | Match | Recall@5 | Recall@10 | MRR |
| :--- | :--- | ---: | ---: | ---: |
| `naive` | file | 1.0000 | 1.0000 | 0.6667 |
| `naive` | symbol | 0.0000 | 0.0000 | 0.0000 |

| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |
| :--- | ---: | ---: | ---: | ---: |
| `flask-test-01` | 1.0000 | 1.0000 | 0.5000 | 2 |
| `flask-test-02` | 1.0000 | 1.0000 | 1.0000 | 1 |
| `flask-test-03` | 1.0000 | 1.0000 | 0.5000 | 2 |

# Ablation Results (flask @ `ab8149664182`, `test` split)

- **Sample size:** 3 answerable questions (2 unanswerable skipped)
- **Embedder mode:** `real`

| Config | Chunking | Lexical | Vector | Graph | File R@5 | File R@10 | File MRR | Index (ms) | p50 (ms) | p95 (ms) |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| A. Naive baseline | Fixed 40-line windows | No | MiniLM | No | 1.0000 | 1.0000 | 0.6667 | 333.15 | 9.33 | 9.75 |
| B. Lexical | Symbol + context | BM25 identifier-aware | No | No | 1.0000 | 1.0000 | 0.8333 | 1037.69 | 4.01 | 4.30 |
| C. Vector | Symbol + context | No | bge-small | No | 1.0000 | 1.0000 | 0.6667 | 646.33 | 15.20 | 17.74 |
| D. Hybrid | Symbol + context | Yes | bge-small (RRF) | No | 1.0000 | 1.0000 | 1.0000 | 1058.16 | 25.83 | 26.90 |
| E. Hybrid + graph | Symbol + context | Yes | bge-small | Yes | 1.0000 | 1.0000 | 1.0000 | 1815.10 | 30.10 | 31.05 |
| F. E + code embed | Symbol + context | Yes | unixcoder-base | Yes | 1.0000 | 1.0000 | 1.0000 | 1948.05 | 49.31 | 50.89 |

# Ablation Results (flask @ `ab8149664182`, `dev` split)

- **Sample size:** 8 answerable questions (2 unanswerable skipped)
- **Embedder mode:** `fake`

| Config | Chunking | Lexical | Vector | Graph | File R@5 | File R@10 | File MRR | Index (ms) | p50 (ms) | p95 (ms) |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| A. Naive baseline | Fixed 40-line windows | No | MiniLM | No | 0.7500 | 0.7500 | 0.5250 | 7938.94 | 0.37 | 0.65 |
| B. Lexical | Symbol + context | BM25 identifier-aware | No | No | 0.8750 | 1.0000 | 0.6823 | 2410.30 | 6.65 | 10.80 |
| C. Vector | Symbol + context | No | bge-small | No | 0.6250 | 0.7500 | 0.4097 | 3069.01 | 0.37 | 0.68 |
| D. Hybrid | Symbol + context | Yes | bge-small (RRF) | No | 0.8750 | 0.8750 | 0.8750 | 2370.79 | 21.89 | 33.07 |
| E. Hybrid + graph | Symbol + context | Yes | bge-small | Yes | 0.8750 | 0.8750 | 0.8750 | 4305.10 | 21.10 | 34.18 |
| F. E + code embed | Symbol + context | Yes | unixcoder-base | Yes | 0.8750 | 0.8750 | 0.8750 | 5630.76 | 21.00 | 34.81 |

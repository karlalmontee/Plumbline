# Ablation Results (flask @ `ab8149664182`, `dev` split)

- **Sample size:** 8 answerable questions (2 unanswerable skipped)
- **Embedder mode:** `real`

| Config | Chunking | Lexical | Vector | Graph | File R@5 | File R@10 | File MRR | Index (ms) | p50 (ms) | p95 (ms) |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| A. Naive baseline | Fixed 40-line windows | No | MiniLM | No | 0.8750 | 0.8750 | 0.6146 | 795.06 | 9.75 | 14514.13 |
| B. Lexical | Symbol + context | BM25 identifier-aware | No | No | 0.8750 | 1.0000 | 0.6823 | 1775.74 | 6.22 | 15.86 |
| C. Vector | Symbol + context | No | bge-small | No | 1.0000 | 1.0000 | 0.7750 | 1131.89 | 22.47 | 1655.45 |
| D. Hybrid | Symbol + context | Yes | bge-small (RRF) | No | 0.8750 | 0.8750 | 0.8750 | 1808.98 | 41.82 | 1714.42 |
| E. Hybrid + graph | Symbol + context | Yes | bge-small | Yes | 0.8750 | 0.8750 | 0.8750 | 2957.04 | 47.62 | 1749.17 |
| F. E + code embed | Symbol + context | Yes | unixcoder-base | Yes | 0.8750 | 0.8750 | 0.8125 | 357657.33 | 57.29 | 65.51 |

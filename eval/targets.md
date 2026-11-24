# Pre-Registered Held-Out Retrieval Targets (M5 — Step 27)

Committed **before** running any retrieval configuration on the held-out `test` split of
`eval/benchmarks/flask_questions.yaml` (`pallets/flask @ ab8149664182b662453a563161aa89013c806dc9`).

## Evaluated Configurations (Real HuggingFace CPU Models)

| Config | Description | Embedder |
| :--- | :--- | :--- |
| `naive` (A) | Fixed 40-line windows, vector only | `sentence-transformers/all-MiniLM-L6-v2` |
| `lexical` (B) | Symbol + context, identifier-aware FTS5 BM25 | None |
| `vector` (C) | Symbol + context, FAISS cosine | `BAAI/bge-small-en-v1.5` |
| `hybrid` (D) | Symbol + context, BM25 + `bge-small` RRF + symbol lookup | `BAAI/bge-small-en-v1.5` |
| `hybrid_graph` (E) | Config D + structural graph expansion (depth 1) | `BAAI/bge-small-en-v1.5` |
| `hybrid_graph_code` (F) | Config E with code-specific CPU embedder | `microsoft/unixcoder-base` |

## Pre-Registered Targets (vs. `naive` Baseline on Held-Out `test` Split)

These are **targets**, not measured results (per `CLAUDE.md` Rule 6). All actuals — including
any configuration that loses to a simpler one — will be reported verbatim in
`eval/results/ablation_test.md` and `docs/adr/0002-retrieval-strategy.md`.

| Metric | Target for Primary Candidate (`hybrid` / `hybrid_graph`) |
| :--- | :--- |
| File Recall@5 | `>= naive + 0.10` (or `1.0000` if ceiling reached) |
| File Recall@10 | `>= naive + 0.10` (or `1.0000` if ceiling reached) |
| File MRR | `>= naive + 0.15` |
| Warm Query Latency (p95, CPU) | `< 100 ms` |
| Code Embedder (`hybrid_graph_code`) vs. `hybrid_graph` | Must beat `hybrid_graph` on File MRR by `>= +0.05` to justify its higher CPU indexing cost; otherwise `bge-small-en-v1.5` remains the default. |

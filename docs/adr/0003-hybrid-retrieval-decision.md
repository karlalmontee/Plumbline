# ADR-0003: Ship Hybrid + Graph Retrieval (`bge-small-en-v1.5` + Identifier-Aware BM25)

- **Status:** Accepted
- **Date:** 2026-11-25
- **Deciders:** Plumbline engineering
- **Spec reference:** Section 6 (Retrieval) of `docs/spec/RepoPilot_v2_Spec.pdf`

## Context

Plumbline needs a single default retrieval configuration for unfamiliar Python repositories
running on CPU without per-repository model training. We pre-registered targets in
`eval/targets.md` (commit `1950de7`) and evaluated all six Spec Section 6 configurations
(Configs A–F) on `pallets/flask @ ab8149664182b662453a563161aa89013c806dc9` using real
pretrained HuggingFace CPU models (`sentence-transformers/all-MiniLM-L6-v2`,
`BAAI/bge-small-en-v1.5`, and `microsoft/unixcoder-base`).

## Decision

Ship **Config E (`hybrid_graph`)** as Plumbline's default retrieval configuration:
- Symbol-aligned contextual chunks (`path`, `qualified_name`, `signature`, `docstring`) with
  pre-chunk secret redaction.
- Identifier-aware SQLite FTS5 BM25 lexical search (`LexicalIndex`).
- Exact/prefix symbol lookup ahead of fuzzy hits.
- FAISS cosine search (`IndexFlatIP`) over `BAAI/bge-small-en-v1.5` (384-dim) with on-disk
  SQLite `(chunk_hash, model_name)` caching.
- Reciprocal Rank Fusion (`k=60`) + depth-1 structural graph expansion (`CALLS`, `ROUTES_TO`,
  `IMPORTS`, `EXTENDS`; decay `0.5`, excluding `CO_CHANGES_WITH`).

Do **not** ship `microsoft/unixcoder-base` (Config F) as the default embedder.

## Measured Results

All numbers below come verbatim from the committed result files (`embedder_mode: real`):

### Dev Split (`pallets/flask @ ab8149664182`, 8 answerable, 2 unanswerable skipped)
Source: `eval/results/ablation_dev.md`, `eval/results/ablation_dev.json`,
`eval/results/ablation_dev.png` (per-config JSONs in `eval/results/<config>.json`).

| Config | File R@5 | File R@10 | File MRR | Index (ms) | p50 (ms) | p95 (ms) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| A. `naive` (`all-MiniLM-L6-v2`) | 0.8750 | 0.8750 | 0.6146 | 795.06 | 9.75 | 14514.13 |
| B. `lexical` (BM25) | 0.8750 | 1.0000 | 0.6823 | 1775.74 | 6.22 | 15.86 |
| C. `vector` (`bge-small-en-v1.5`) | 1.0000 | 1.0000 | 0.7750 | 1131.89 | 22.47 | 1655.45 |
| D. `hybrid` (BM25 + `bge-small` RRF) | 0.8750 | 0.8750 | 0.8750 | 1808.98 | 41.82 | 1714.42 |
| E. `hybrid_graph` (D + graph) | 0.8750 | 0.8750 | 0.8750 | 2957.04 | 47.62 | 1749.17 |
| F. `hybrid_graph_code` (`unixcoder-base`) | 0.8750 | 0.8750 | 0.8125 | 357657.33 | 57.29 | 65.51 |

### Held-Out Test Split (`pallets/flask @ ab8149664182`, 3 answerable, 2 unanswerable skipped)
Source: `eval/results/heldout/ablation_test.md`, `eval/results/heldout/ablation_test.json`,
`eval/results/heldout/ablation_test.png` (per-config JSONs in `eval/results/heldout/<config>.json`).
Query latency below is warm CPU latency (embedder warmed up prior to timing).

| Config | File R@5 | File R@10 | File MRR | Index (ms) | p50 (ms) | p95 (ms) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| A. `naive` (`all-MiniLM-L6-v2`) | 1.0000 | 1.0000 | 0.6667 | 333.15 | 9.33 | 9.75 |
| B. `lexical` (BM25) | 1.0000 | 1.0000 | 0.8333 | 1037.69 | 4.01 | 4.30 |
| C. `vector` (`bge-small-en-v1.5`) | 1.0000 | 1.0000 | 0.6667 | 646.33 | 15.20 | 17.74 |
| D. `hybrid` (BM25 + `bge-small` RRF) | 1.0000 | 1.0000 | 1.0000 | 1058.16 | 25.83 | 26.90 |
| E. `hybrid_graph` (D + graph) | 1.0000 | 1.0000 | 1.0000 | 1815.10 | 30.10 | 31.05 |
| F. `hybrid_graph_code` (`unixcoder-base`) | 1.0000 | 1.0000 | 1.0000 | 1948.05 | 49.31 | 50.89 |

## Why Config E (`hybrid_graph`) Was Chosen

1. **Highest MRR on both splits:** `0.8750` on `dev` (`+0.2604` vs `naive`, `+0.1927` vs `lexical`, `+0.1000` vs `vector`) and `1.0000` on held-out `test` (`+0.3333` vs `naive`, exceeding the pre-registered `+0.15` MRR target in `eval/targets.md`).
2. **Low warm CPU latency:** `p50 30.10 ms`, `p95 31.05 ms` on held-out `test` (well below the `< 100 ms` target in `eval/targets.md`).
3. **Code-specific embedder rejected on measured evidence:** Config F (`microsoft/unixcoder-base`) scored lower than Config E on `dev` MRR (`0.8125` vs `0.8750`), tied on `test` (`1.0000`), required `357,657 ms` cold CPU indexing vs `bge-small`, and ran slower at query time (`p95 50.89 ms` vs `31.05 ms`), failing the pre-registered `+0.05` MRR requirement in `eval/targets.md`.
4. **Structural context for M6:** Compared to Config D (`hybrid`, `p95 26.90 ms`), Config E adds only `~4.15 ms` warm p95 latency while automatically surfacing callers, callees, imports, and base classes for multi-hop investigation.

## Where Config E Underperforms

- **Recall@5 and Recall@10 on `dev`:** Config E achieved `0.8750` File Recall@5 and `0.8750` File Recall@10 on `dev`, **underperforming** `C. vector` (`1.0000` R@5, `1.0000` R@10) and `B. lexical` (`1.0000` R@10) because one `dev` question (`flask-dev-07`, `render_template`) was missed in the top 10 after overlap deduplication and hybrid fusion.
- **Query latency vs. `lexical`:** Config E's warm `p95` (`31.05 ms`) is ~7× slower than pure `B. lexical` (`4.30 ms`), and requires loading a ~130 MB HuggingFace model on cold start.
- **No measurable gain over Config D on single-file questions:** On both `dev` and `test`, Config E tied Config D (`0.8750` dev MRR, `1.0000` test MRR); graph expansion's value is expected primarily on multi-hop/cross-file questions not yet represented in the 3-question `flask` `test` split.
- **Symbol-level matching on `src/`-layout repos:** All configs recorded `0.0000` Symbol MRR on `pallets/flask` because `module_name_from_path("src/flask/...")` currently prefixes `src.` whereas `eval/benchmarks/flask_questions.yaml` lists `flask.*`.
- **Small held-out sample size:** The `flask` `test` split has only 3 answerable questions (all configs saturated R@5/R@10 at `1.0000`).

## Consequences

- **Positive:** Strong top-1 ranking (`MRR 0.8750` dev, `1.0000` test) with sub-35 ms warm CPU p95 and deterministic graph neighbour provenance for M6.
- **Negative:** Requires optional `sentence-transformers` + CPU PyTorch for real embeddings (CI stays fast using `FakeDeterministicEmbedder`), and has slightly lower `dev` Recall@10 than pure `lexical` or `vector` until overlap-dedupe/RRF fusion is tuned on a larger dev set.
- **Follow-ups:** Add a second benchmark repository (`encode/httpx` or `pallets/click` from `eval/benchmarks/repos.yaml`), review `needs_review: true` spans in `eval/benchmarks/flask_questions.yaml`, and evaluate `src/`-layout module normalization.

## Evidence

- `eval/targets.md` (pre-registered at commit `1950de7`)
- `eval/results/ablation_dev.md`, `eval/results/ablation_dev.json`, `eval/results/ablation_dev.png`
- `eval/results/naive.json`, `eval/results/lexical.json`, `eval/results/vector.json`, `eval/results/hybrid.json`, `eval/results/hybrid_graph.json`, `eval/results/hybrid_graph_code.json`
- `eval/results/heldout/ablation_test.md`, `eval/results/heldout/ablation_test.json`, `eval/results/heldout/ablation_test.png`
- `eval/results/heldout/naive.json`, `eval/results/heldout/lexical.json`, `eval/results/heldout/vector.json`, `eval/results/heldout/hybrid.json`, `eval/results/heldout/hybrid_graph.json`, `eval/results/heldout/hybrid_graph_code.json`

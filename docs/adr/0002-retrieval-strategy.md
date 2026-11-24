# ADR-0002: Use Hybrid Retrieval (BM25 + bge-small-en-v1.5 + Graph Expansion) as Default

- **Status:** Accepted
- **Date:** 2026-11-25
- **Deciders:** Plumbline engineering
- **Spec reference:** Section 6 (Retrieval) of `docs/spec/RepoPilot_v2_Spec.pdf`

## Context

Plumbline must retrieve relevant code spans for unfamiliar repositories on CPU without training
per-repository models, while staying fast enough for interactive investigation (`p95 < 100 ms`
warm query latency) and honest about retrieval quality. We evaluated all six ablation configs
(A–F) from Spec Section 6 on `pallets/flask @ ab8149664182` using real pretrained HuggingFace
CPU models (`sentence-transformers/all-MiniLM-L6-v2`, `BAAI/bge-small-en-v1.5`, and
`microsoft/unixcoder-base`) against targets pre-registered in `eval/targets.md` (commit
`1950de7`) before touching the held-out `test` split.

## Decision

Adopt **Config E (`hybrid_graph`)** — symbol-aligned contextual chunks + identifier-aware SQLite
FTS5 BM25 + `BAAI/bge-small-en-v1.5` FAISS cosine search fused with Reciprocal Rank Fusion
(RRF, `k=60`) + exact/prefix symbol lookup + structural graph expansion (depth 1, decay 0.5) —
as Plumbline's default retrieval configuration. Keep `BAAI/bge-small-en-v1.5` rather than
`microsoft/unixcoder-base` as the default embedder.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| A. Naive baseline (`all-MiniLM-L6-v2`, 40-line windows) | Fast indexing (`333 ms` cached), simple | Lower MRR (`0.6146` dev, `0.6667` test), no symbol spans | Outperformed on MRR by Lexical and Hybrid on both splits. |
| B. Lexical only (identifier-aware FTS5 BM25) | Zero model download, fastest query latency (`p95 4.30 ms`), strong Recall@10 (`1.0000`) | Lower MRR than Hybrid (`0.6823` vs `0.8750` dev; `0.8333` vs `1.0000` test) on conceptual queries | Kept as fallback / no-ML mode, not default. |
| C. Vector only (`bge-small-en-v1.5`) | Strong `dev` Recall@5 (`1.0000`), `p95 17.74 ms` | Lost to simpler Lexical BM25 on held-out `test` MRR (`0.6667` vs `0.8333`) | Pure vector search misses exact identifier specificity. |
| D. Hybrid (BM25 + `bge-small` RRF, no graph) | Ties Config E on single-file questions (`MRR 0.8750` dev, `1.0000` test), slightly faster (`p95 26.90 ms`) | Does not surface callers/callees/base classes automatically | Config E adds only ~4 ms p95 (`31.05 ms`) and provides structural neighbours for multi-hop investigation. |
| F. Hybrid + graph + `microsoft/unixcoder-base` | Code-pretrained representations | Lost to `bge-small` on `dev` MRR (`0.8125` vs `0.8750`), tied on `test` (`1.0000`), required `357.7 s` cold CPU indexing vs `bge-small`, and needed `max_seq_length=512` truncation | Failed the pre-registered bar (`>= +0.05` MRR over `hybrid_graph`) to justify its higher CPU cost. |

## Consequences

- **Positive:** Achieves `1.0000` File MRR on held-out `test` (`+0.3333` over `naive`, exceeding the `+0.15` pre-registered target) with `31.05 ms` warm p95 CPU latency (`< 100 ms` target).
- **Negative:** Requires ~130 MB download for `BAAI/bge-small-en-v1.5` when running in `--embedder-mode real` (mitigated by SQLite `(chunk_hash, model_name)` caching and offline `FakeDeterministicEmbedder` in CI).
- **Follow-ups:** Expand held-out evaluation to a second benchmark repository (`encode/httpx` or `pallets/click`) and complete manual review of `needs_review: true` spans in `eval/benchmarks/flask_questions.yaml`.

## Evidence

- Pre-registered targets: `eval/targets.md` (committed at `1950de7`, prior to held-out runs).
- `dev` split (8 answerable, 2 unanswerable skipped, `embedder_mode: real`): `eval/results/ablation_dev.md`, `eval/results/ablation_dev.json`, `eval/results/ablation_dev.png`.
- Held-out `test` split (3 answerable, 2 unanswerable skipped, `embedder_mode: real`): `eval/results/heldout/ablation_test.md`, `eval/results/heldout/ablation_test.json`, `eval/results/heldout/ablation_test.png`.
- Note on sample size: The held-out `test` split on `flask` has only 3 answerable questions (ceiling reached at `1.0000` R@5/R@10 for all configs). Decisions should be re-checked once a larger multi-repository held-out set is reviewed.

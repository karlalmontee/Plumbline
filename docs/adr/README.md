# docs/adr

Architecture decision records. Copy [0000-template.md](0000-template.md) for each new decision.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-python-first-sqlite-faiss-single-container.md) | Python first; SQLite (FTS5) + FAISS in one container; no accounts; GitHub URLs only | Accepted |
| [0002](0002-treesitter-plus-resolution-layer.md) | Use Tree-sitter plus a deterministic resolution layer instead of an LLM-built graph | Accepted |
| [0003](0003-hybrid-retrieval-decision.md) | Ship Hybrid + Graph Retrieval (`bge-small-en-v1.5` + Identifier-Aware BM25) | Accepted |
| [0004](0004-claim-verifier-guarantees-and-limits.md) | Verify claims deterministically with ClaimVerifier and state clearly what it does and does not prove | Accepted |
| [0005](0005-revision-pinning-and-citation-binding.md) | Pin every analysis to a 40-hex commit SHA and bind citations with 1-based inclusive spans | Accepted |
| [0006](0006-zero-execution-and-zip-upload-deferred.md) | Never execute imported repository code and defer ZIP upload | Accepted |

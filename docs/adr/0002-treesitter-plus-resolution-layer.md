# ADR-0002: Use Tree-sitter plus a deterministic resolution layer instead of an LLM-built graph

- **Status:** Accepted
- **Date:** 2026-11-29
- **Deciders:** Plumbline maintainers
- **Spec reference:** Sections 4, 5, 10 of `docs/spec/RepoPilot_v2_Spec.txt`

## Context

Plumbline needs a structural code graph (`IMPORTS`, `DEFINES`, `CALLS`, `EXTENDS`, `ROUTES_TO`, `REFERENCES`) to power dependency exploration, 5-tier change-impact analysis, architecture health (cycles, coupling, SDP), revision diffs, and claim edge verification. Building this graph via an LLM is expensive, non-deterministic, slow on medium repositories, and prone to fabricating edges that do not exist in source code. On the other hand, running full language compilers (`mypy`, `pyright`, `tsc`) requires installing untrusted repository dependencies, violating our zero-execution security rule (ADR-0006).

## Decision

Parse source files statically with Tree-sitter (`tree-sitter-python`, `tree-sitter-typescript`, `tree-sitter-javascript`) and run a deterministic, multi-step resolution layer on top of the extracted ASTs. Every edge carries explicit provenance (`origin`: `parser`, `resolver`, `heuristic`, `history`; `resolution_method`: `local_scope`, `import_map`, `module_attr`, `reexport`, `self_method`, `inheritance`, `textual`; `confidence` in `[0, 1]`; and source evidence line spans). Unresolved or ambiguous dynamic calls are downgraded to heuristic `REFERENCES` rather than fabricated as high-confidence `CALLS`.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
| --- | --- | --- | --- |
| LLM-built code graph | Can guess dynamic dispatch and framework wiring | Non-deterministic, costly at indexing time, hallucinates edges, cannot serve as an independent oracle for `ClaimVerifier` | Breaks verifiability and determinism; defeats the thesis of independent verification. |
| Full type-checker / LSP (`pyright`, `tsc`) | Resolves local variable types and generics accurately | Requires installing repo dependencies or running build tooling; higher RAM (>512 MB on free tier) | Violates zero-execution security boundary and free-tier container memory limits. |
| Regex / grep-only extraction | Zero parser dependencies | High false positives on comments/strings; no nested scopes, inheritance, or accurate line spans | Unreliable for structural impact and cycle detection. |

## Consequences

- **Positive:** 100% deterministic, zero-LLM indexing, zero code execution, fast incremental parsing, and explicit edge provenance so users can distinguish resolved calls from heuristic references.
- **Negative:** Without a full type-checker, method calls on untyped local variables or function parameters (e.g. `svc.compute_fee()` in Python or `svc.describe()` in TypeScript) fall back to heuristic `REFERENCES` (`textual`) instead of high-confidence `CALLS`.
- **Follow-ups:** Add optional intra-procedural type inference for simple constructor assignments (`x = MyClass()`) and multi-segment `module.Class.method` resolution.

## Evidence

- Python call-resolution benchmark: `eval/results/resolution.json` (`42` sites: Precision `0.9500`, Recall `0.9500`, `38` TP / `2` FP / `2` FN / `2` TN).
- TypeScript call-resolution benchmark: `eval/results/ts_resolution.json` (`13` sites: Precision `1.0000`, Recall `1.0000`, `11` TP / `0` FP / `0` FN / `2` TN).
- Per-language summary: `eval/results/per_language.md`.

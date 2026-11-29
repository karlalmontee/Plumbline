# ADR-0005: Pin every analysis to a 40-hex commit SHA and bind citations with 1-based inclusive spans

- **Status:** Accepted
- **Date:** 2026-11-29
- **Deciders:** Plumbline maintainers
- **Spec reference:** Sections 6, 8, 12 of `docs/spec/RepoPilot_v2_Spec.txt`

## Context

Branch names such as `main` move continuously. If an architecture graph, cached answer, or citation references `main:src/app.py:42-58`, any subsequent push invalidates the line numbers and breaks reproducibility. Furthermore, Tree-sitter uses 0-based byte/row coordinates while editors, GitHub links, and developers use 1-based inclusive line numbers.

## Decision

1. **Commit SHA pinning:** Resolve every branch or tag to a full 40-character lowercase hexadecimal commit SHA (`^[0-9a-f]{40}$`) *before* checking out files. Store `(repository_id, commit_sha, config_hash)` as the unique identity of a `revision` in SQLite. Bind every file, symbol, edge, chunk, cached answer, and `ClaimCitation` to that exact `commit_sha`.
2. **Idempotent caching:** Key the SQLite answer cache on `(commit_sha, normalized_question, model_name, config_hash)` so answers never go stale across commits or parser/config upgrades.
3. **Line-number convention:** Convert Tree-sitter 0-based rows to **1-based inclusive** `(start_line, end_line)` immediately at parse time. Every SQLite column, API response, CLI output, MCP payload, and UI code viewer uses 1-based inclusive line numbers.
4. **Local non-git snapshots:** When indexing a local non-git directory (e.g. fixtures via `repopilot index`), derive a deterministic 40-hex SHA-1 content digest over `(path, content_hash)` of scanned files unless `--commit-sha` is explicitly provided.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
| --- | --- | --- | --- |
| Key revisions by branch name (`main`) | Familiar to users | Silent citation drift whenever the branch advances; breaks reproducibility | Incompatible with verifiable citations. |
| Store 0-based line numbers internally | Matches Tree-sitter directly | Off-by-one bugs at API/UI/verifier boundaries | 1-based inclusive everywhere eliminates boundary translation bugs. |

## Consequences

- **Positive:** Citations never drift; re-indexing an already-indexed `(repo, commit_sha, config_hash)` is an instant idempotent no-op; architectural diffs (`GET /api/diff?base=&head=`) compare exact immutable snapshots.
- **Negative:** Users tracking a moving branch must trigger a new index job to analyze newer commits.
- **Follow-ups:** Keep `config_hash` updated whenever parser or chunking behavior changes so old revisions do not collide with new indexes.

## Evidence

- Schema CHECK constraints & tests: `apps/api/src/plumbline/db/models.py`, `apps/api/tests/test_db.py`, `apps/api/tests/test_revision_diff.py`.
- Fetcher commit-pinning tests: `apps/api/tests/test_fetcher.py`.

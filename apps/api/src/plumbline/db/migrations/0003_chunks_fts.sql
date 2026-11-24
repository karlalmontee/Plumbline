-- 0003_chunks_fts: SQLite FTS5 BM25 lexical index over identifier-aware chunks (step 22).

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_key UNINDEXED,
    revision_id UNINDEXED,
    path UNINDEXED,
    qualified_name UNINDEXED,
    start_line UNINDEXED,
    end_line UNINDEXED,
    symbol_tokens,
    header_tokens,
    body_tokens,
    tokenize = "unicode61 tokenchars '_'"
);

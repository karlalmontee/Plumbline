"""SQLite FTS5 BM25 lexical search index with identifier-aware tokenization (step 22)."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from plumbline.search.chunking import ChunkSpec
from plumbline.search.tokenizer import build_fts_query, tokenize_for_fts

_FTS_SCHEMA_SQL = """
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
"""


@dataclass(frozen=True, slots=True)
class LexicalHit:
    """One ranked BM25 search hit from the SQLite FTS5 index."""

    chunk_key: str
    revision_id: int
    path: str
    qualified_name: str | None
    start_line: int
    end_line: int
    score: float


class LexicalIndex:
    """SQLite FTS5 BM25 index over identifier-aware tokenized chunks.

    Column weights in BM25 prioritise ``symbol_tokens`` (10.0) over ``header_tokens`` (4.0)
    and ``body_tokens`` (1.0) so searching an exact identifier ranks the defining symbol first.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def ensure_schema(self) -> None:
        """Create the ``chunks_fts`` virtual table if it does not already exist."""
        with self._conn:
            self._conn.executescript(_FTS_SCHEMA_SQL)

    def clear_revision(self, revision_id: int) -> None:
        """Delete all FTS5 rows belonging to ``revision_id``."""
        with self._conn:
            self._conn.execute(
                "DELETE FROM chunks_fts WHERE revision_id = ?",
                (str(revision_id),),
            )

    def index_chunks(self, revision_id: int, chunks: Sequence[ChunkSpec]) -> int:
        """Replace and index all ``chunks`` for ``revision_id`` in FTS5."""
        self.ensure_schema()
        rows = []
        for idx, chunk in enumerate(chunks):
            chunk_key = f"{chunk.path}:{chunk.start_line}-{chunk.end_line}:{idx}"
            # Keep symbol_tokens focused on the defining symbol's own name so parent-class
            # names in qualified_name (already indexed in header_tokens) don't let short methods
            # outrank the defining class itself on exact-identifier queries.
            symbol_tokens = tokenize_for_fts(chunk.symbol_name) if chunk.symbol_name else ""
            header_tokens = tokenize_for_fts(chunk.header)
            body_tokens = tokenize_for_fts(chunk.text)
            rows.append(
                (
                    chunk_key,
                    str(revision_id),
                    chunk.path,
                    chunk.qualified_name or "",
                    str(chunk.start_line),
                    str(chunk.end_line),
                    symbol_tokens,
                    header_tokens,
                    body_tokens,
                )
            )

        with self._conn:
            self._conn.execute(
                "DELETE FROM chunks_fts WHERE revision_id = ?",
                (str(revision_id),),
            )
            if rows:
                self._conn.executemany(
                    "INSERT INTO chunks_fts ("
                    "  chunk_key, revision_id, path, qualified_name, start_line, end_line,"
                    "  symbol_tokens, header_tokens, body_tokens"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
        return len(rows)

    def search(
        self,
        revision_id: int,
        query: str,
        *,
        limit: int = 10,
    ) -> list[LexicalHit]:
        """Search ``revision_id`` using BM25 over identifier-aware FTS5 tokens."""
        if limit < 1:
            raise ValueError("limit must be >= 1")
        fts_query = build_fts_query(query)
        if not fts_query:
            return []

        norm_query = query.strip().lower()
        escaped_like = norm_query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = self._conn.execute(
            "SELECT chunk_key, revision_id, path, qualified_name, start_line, end_line,"
            "       bm25(chunks_fts, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 10.0, 4.0, 1.0) AS rank_score"
            " FROM chunks_fts"
            " WHERE chunks_fts MATCH ? AND revision_id = ?"
            " ORDER BY"
            "   CASE"
            "     WHEN lower(qualified_name) = ? THEN 0"
            "     WHEN lower(qualified_name) LIKE ? ESCAPE '\\' THEN 1"
            "     ELSE 2"
            "   END ASC,"
            "   rank_score ASC, path ASC, CAST(start_line AS INTEGER) ASC"
            " LIMIT ?",
            (fts_query, str(revision_id), norm_query, f"%.{escaped_like}", limit),
        ).fetchall()

        hits: list[LexicalHit] = []
        for row in rows:
            qname = str(row["qualified_name"])
            hits.append(
                LexicalHit(
                    chunk_key=str(row["chunk_key"]),
                    revision_id=int(row["revision_id"]),
                    path=str(row["path"]),
                    qualified_name=qname if qname else None,
                    start_line=int(row["start_line"]),
                    end_line=int(row["end_line"]),
                    score=round(-float(row["rank_score"]), 6),
                )
            )
        return hits

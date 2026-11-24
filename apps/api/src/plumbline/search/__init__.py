"""Contextual/naive chunking, identifier-aware tokenization, and FTS5 BM25 lexical search."""

from plumbline.search.chunking import (
    DEFAULT_OVERLAP_LINES,
    DEFAULT_WINDOW_LINES,
    ChunkSpec,
    build_contextual_chunks,
    build_naive_chunks,
    chunk_specs_to_chunk_ins,
)
from plumbline.search.lexical import LexicalHit, LexicalIndex
from plumbline.search.tokenizer import (
    build_fts_query,
    tokenize_for_fts,
    tokenize_identifier,
    tokenize_text,
)

__all__ = [
    "DEFAULT_OVERLAP_LINES",
    "DEFAULT_WINDOW_LINES",
    "ChunkSpec",
    "LexicalHit",
    "LexicalIndex",
    "build_contextual_chunks",
    "build_fts_query",
    "build_naive_chunks",
    "chunk_specs_to_chunk_ins",
    "tokenize_for_fts",
    "tokenize_identifier",
    "tokenize_text",
]

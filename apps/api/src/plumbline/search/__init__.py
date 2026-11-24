"""Chunking, tokenization, FTS5 BM25 lexical search, embeddings, and FAISS vector index."""

from plumbline.search.chunking import (
    DEFAULT_OVERLAP_LINES,
    DEFAULT_WINDOW_LINES,
    ChunkSpec,
    build_contextual_chunks,
    build_naive_chunks,
    chunk_specs_to_chunk_ins,
)
from plumbline.search.embeddings import (
    BGE_SMALL_MODEL,
    MINILM_MODEL,
    UNIXCODER_MODEL,
    BgeSmallEmbedder,
    CacheStats,
    CodeEmbedder,
    EmbeddingAdapter,
    EmbeddingCache,
    FakeDeterministicEmbedder,
    MiniLMEmbedder,
    SentenceTransformerEmbedder,
    create_embedder,
)
from plumbline.search.lexical import LexicalHit, LexicalIndex
from plumbline.search.tokenizer import (
    build_fts_query,
    tokenize_for_fts,
    tokenize_identifier,
    tokenize_text,
)
from plumbline.search.vector_index import FaissVectorIndex, IndexedChunkMeta, VectorHit

__all__ = [
    "BGE_SMALL_MODEL",
    "DEFAULT_OVERLAP_LINES",
    "DEFAULT_WINDOW_LINES",
    "MINILM_MODEL",
    "UNIXCODER_MODEL",
    "BgeSmallEmbedder",
    "CacheStats",
    "ChunkSpec",
    "CodeEmbedder",
    "EmbeddingAdapter",
    "EmbeddingCache",
    "FaissVectorIndex",
    "FakeDeterministicEmbedder",
    "IndexedChunkMeta",
    "LexicalHit",
    "LexicalIndex",
    "MiniLMEmbedder",
    "SentenceTransformerEmbedder",
    "VectorHit",
    "build_contextual_chunks",
    "build_fts_query",
    "build_naive_chunks",
    "chunk_specs_to_chunk_ins",
    "create_embedder",
    "tokenize_for_fts",
    "tokenize_identifier",
    "tokenize_text",
]

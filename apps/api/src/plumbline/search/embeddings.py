"""Embedding adapter interface, model implementations, and on-disk embedding cache (step 24).

All adapters emit L2-normalized ``float32`` vectors so FAISS inner-product search (``IndexFlatIP``)
computes exact cosine similarity. Real HuggingFace models are lazily imported from the optional
``sentence-transformers`` extra so unit tests run offline with ``FakeDeterministicEmbedder``.
"""

from __future__ import annotations

import hashlib
import importlib
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np
from numpy.typing import NDArray

from plumbline.search.chunking import ChunkSpec
from plumbline.search.tokenizer import tokenize_text

Float32Array = NDArray[np.float32]

BGE_SMALL_MODEL = "BAAI/bge-small-en-v1.5"
MINILM_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
UNIXCODER_MODEL = "microsoft/unixcoder-base"

_BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def _l2_normalize(matrix: Float32Array) -> Float32Array:
    """L2-normalize rows of a 2D ``float32`` matrix in-place-safe fashion."""
    if matrix.size == 0:
        return matrix.astype(np.float32, copy=False)
    arr = np.asarray(matrix, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    safe_norms = np.where(norms > 0.0, norms, 1.0)
    normalized: Float32Array = (arr / safe_norms).astype(np.float32, copy=False)
    return normalized


@runtime_checkable
class EmbeddingAdapter(Protocol):
    """Uniform interface for dense text/code embedding models."""

    @property
    def model_name(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed_texts(self, texts: Sequence[str]) -> Float32Array:
        """Return an L2-normalized ``(N, dimension)`` ``float32`` matrix."""
        ...

    def embed_query(self, query: str) -> Float32Array:
        """Return an L2-normalized 1D ``(dimension,)`` ``float32`` vector."""
        ...


class SentenceTransformerEmbedder:
    """Lazy CPU embedding adapter backed by ``sentence-transformers``."""

    def __init__(
        self,
        model_id: str,
        dimension: int,
        *,
        query_prefix: str = "",
        max_seq_length: int | None = None,
        device: str = "cpu",
    ) -> None:
        if dimension < 1:
            raise ValueError("dimension must be >= 1")
        self._model_name = model_id
        self._dimension = dimension
        self._query_prefix = query_prefix
        self._max_seq_length = max_seq_length
        self._device = device
        self._model: Any | None = None

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        return self._dimension

    def _load_model(self) -> Any:
        if self._model is None:
            try:
                st_mod = importlib.import_module("sentence_transformers")
            except ImportError as exc:
                raise RuntimeError(
                    "sentence-transformers is required to run real embedding models. "
                    'Install it with: pip install -e ".[embeddings]"'
                ) from exc
            model = st_mod.SentenceTransformer(self._model_name, device=self._device)
            if self._max_seq_length is not None:
                model.max_seq_length = self._max_seq_length
            self._model = model
        return self._model

    def embed_texts(self, texts: Sequence[str]) -> Float32Array:
        if not texts:
            return np.zeros((0, self._dimension), dtype=np.float32)
        model = self._load_model()
        raw = model.encode(
            list(texts),
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        arr = np.asarray(raw, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        return _l2_normalize(arr)

    def embed_query(self, query: str) -> Float32Array:
        prefixed = f"{self._query_prefix}{query}" if self._query_prefix else query
        mat = self.embed_texts([prefixed])
        vec: Float32Array = mat[0]
        return vec


class BgeSmallEmbedder(SentenceTransformerEmbedder):
    """``BAAI/bge-small-en-v1.5`` (384-dim CPU-friendly general embedding model)."""

    def __init__(self, *, device: str = "cpu") -> None:
        super().__init__(
            BGE_SMALL_MODEL,
            dimension=384,
            query_prefix=_BGE_QUERY_PREFIX,
            device=device,
        )


class MiniLMEmbedder(SentenceTransformerEmbedder):
    """``sentence-transformers/all-MiniLM-L6-v2`` (384-dim lightweight baseline model)."""

    def __init__(self, *, device: str = "cpu") -> None:
        super().__init__(MINILM_MODEL, dimension=384, device=device)


class CodeEmbedder(SentenceTransformerEmbedder):
    """CPU-friendly code-specific embedding model (default: ``microsoft/unixcoder-base``).

    ``microsoft/unixcoder-base`` (126M params, 768-dim, MIT license) runs on CPU without
    ``trust_remote_code``; callers can pass another model ID if preferred.
    """

    def __init__(
        self,
        model_id: str = UNIXCODER_MODEL,
        dimension: int = 768,
        *,
        max_seq_length: int = 512,
        device: str = "cpu",
    ) -> None:
        super().__init__(
            model_id,
            dimension=dimension,
            max_seq_length=max_seq_length,
            device=device,
        )


class FakeDeterministicEmbedder:
    """Offline deterministic hashed-token embedder for fast, reproducible unit tests.

    Projects identifier-aware tokens into a fixed-dimension L2-normalized ``float32`` vector
    using SHA-256 feature hashing, so semantically overlapping code/queries share high cosine
    similarity without downloading any weights. Tracks ``embed_calls`` and ``texts_embedded``
    so tests can verify embedding cache hits directly.
    """

    def __init__(
        self,
        *,
        model_name: str = "fake-deterministic-v1",
        dimension: int = 64,
    ) -> None:
        if dimension < 4:
            raise ValueError("dimension must be >= 4")
        self._model_name = model_name
        self._dimension = dimension
        self.embed_calls = 0
        self.texts_embedded = 0

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        return self._dimension

    def _encode_one(self, text: str) -> Float32Array:
        vec = np.zeros(self._dimension, dtype=np.float32)
        tokens = tokenize_text(text)
        if not tokens:
            vec[0] = 1.0
            return vec
        for tok in tokens:
            digest = hashlib.sha256(f"{self._model_name}:{tok}".encode()).digest()
            bucket = int.from_bytes(digest[:4], "big") % self._dimension
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[bucket] += sign
        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec = (vec / norm).astype(np.float32, copy=False)
        else:
            vec[0] = 1.0
        return vec

    def embed_texts(self, texts: Sequence[str]) -> Float32Array:
        self.embed_calls += 1
        self.texts_embedded += len(texts)
        if not texts:
            return np.zeros((0, self._dimension), dtype=np.float32)
        mat = np.stack([self._encode_one(t) for t in texts], axis=0).astype(np.float32, copy=False)
        return _l2_normalize(mat)

    def embed_query(self, query: str) -> Float32Array:
        mat = self.embed_texts([query])
        vec: Float32Array = mat[0]
        return vec


def create_embedder(name: str, *, device: str = "cpu") -> EmbeddingAdapter:
    """Factory returning an ``EmbeddingAdapter`` by short alias or full HuggingFace model ID."""
    key = name.strip().lower()
    if key in ("bge-small", "bge-small-en-v1.5", BGE_SMALL_MODEL.lower()):
        return BgeSmallEmbedder(device=device)
    if key in ("minilm", "all-minilm-l6-v2", MINILM_MODEL.lower()):
        return MiniLMEmbedder(device=device)
    if key in ("code", "unixcoder", "unixcoder-base", UNIXCODER_MODEL.lower()):
        return CodeEmbedder(device=device)
    if key in ("fake", "fake-deterministic", "fake-deterministic-v1"):
        return FakeDeterministicEmbedder()
    raise ValueError(
        f"Unknown embedder {name!r}. Supported: bge-small-en-v1.5, all-MiniLM-L6-v2, "
        "unixcoder-base (code), fake."
    )


# ========================================================================= on-disk cache


@dataclass(frozen=True, slots=True)
class CacheStats:
    """Embedding cache hit/miss counts for one indexing batch."""

    hits: int
    misses: int

    @property
    def total(self) -> int:
        return self.hits + self.misses


class EmbeddingCache:
    """On-disk SQLite cache for chunk embeddings keyed by ``(chunk_hash, model_name)``."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path))
        with self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS embedding_cache ("
                "  chunk_hash TEXT NOT NULL,"
                "  model_name TEXT NOT NULL,"
                "  dimension INTEGER NOT NULL,"
                "  vector BLOB NOT NULL,"
                "  PRIMARY KEY (chunk_hash, model_name)"
                ")"
            )

    @property
    def db_path(self) -> Path:
        return self._db_path

    def close(self) -> None:
        self._conn.close()

    def get_many(
        self,
        model_name: str,
        chunk_hashes: Sequence[str],
        *,
        expected_dimension: int,
    ) -> dict[str, Float32Array]:
        """Fetch cached vectors for ``chunk_hashes`` under ``model_name``."""
        unique_hashes = list(dict.fromkeys(chunk_hashes))
        if not unique_hashes:
            return {}
        found: dict[str, Float32Array] = {}
        # SQLite parameter limit safety: query in batches of 500
        for offset in range(0, len(unique_hashes), 500):
            batch = unique_hashes[offset : offset + 500]
            marks = ", ".join("?" for _ in batch)
            rows = self._conn.execute(
                f"SELECT chunk_hash, dimension, vector FROM embedding_cache"  # noqa: S608
                f" WHERE model_name = ? AND chunk_hash IN ({marks})",
                (model_name, *batch),
            ).fetchall()
            for chash, dim, blob in rows:
                if int(dim) != expected_dimension:
                    continue
                vec = np.frombuffer(blob, dtype=np.float32).copy()
                if vec.shape == (expected_dimension,):
                    found[str(chash)] = vec
        return found

    def put_many(
        self,
        model_name: str,
        dimension: int,
        vectors_by_hash: dict[str, Float32Array],
    ) -> None:
        """Persist ``(chunk_hash, model_name) -> vector`` entries atomically."""
        if not vectors_by_hash:
            return
        rows = [
            (chash, model_name, dimension, vec.astype(np.float32, copy=False).tobytes())
            for chash, vec in vectors_by_hash.items()
        ]
        with self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO embedding_cache"
                " (chunk_hash, model_name, dimension, vector)"
                " VALUES (?, ?, ?, ?)",
                rows,
            )

    def embed_chunks(
        self,
        embedder: EmbeddingAdapter,
        chunks: Sequence[ChunkSpec],
    ) -> tuple[Float32Array, CacheStats]:
        """Embed ``chunks`` using the cache, calling ``embedder`` only on cache misses."""
        if not chunks:
            return np.zeros((0, embedder.dimension), dtype=np.float32), CacheStats(hits=0, misses=0)

        hashes = [c.chunk_hash for c in chunks]
        cached = self.get_many(
            embedder.model_name,
            hashes,
            expected_dimension=embedder.dimension,
        )

        # Deduplicate misses by chunk_hash so identical chunks are embedded at most once.
        miss_texts_by_hash: dict[str, str] = {}
        hits = 0
        misses = 0
        for chunk in chunks:
            if chunk.chunk_hash in cached:
                hits += 1
            else:
                misses += 1
                if chunk.chunk_hash not in miss_texts_by_hash:
                    miss_texts_by_hash[chunk.chunk_hash] = chunk.contextual_text

        if miss_texts_by_hash:
            miss_hashes = list(miss_texts_by_hash.keys())
            miss_texts = [miss_texts_by_hash[h] for h in miss_hashes]
            computed = embedder.embed_texts(miss_texts)
            new_entries = {chash: computed[idx] for idx, chash in enumerate(miss_hashes)}
            self.put_many(embedder.model_name, embedder.dimension, new_entries)
            cached.update(new_entries)

        matrix = np.stack([cached[c.chunk_hash] for c in chunks], axis=0).astype(
            np.float32, copy=False
        )
        return _l2_normalize(matrix), CacheStats(hits=hits, misses=misses)

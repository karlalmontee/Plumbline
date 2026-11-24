"""FAISS vector index with persistence and cached chunk embeddings (step 24)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import faiss
import numpy as np

from plumbline.search.chunking import ChunkSpec
from plumbline.search.embeddings import CacheStats, EmbeddingAdapter, EmbeddingCache


@dataclass(frozen=True, slots=True)
class IndexedChunkMeta:
    """Serializable metadata stored alongside each FAISS vector row."""

    chunk_key: str
    chunk_hash: str
    path: str
    qualified_name: str | None
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class VectorHit:
    """One ranked cosine-similarity hit from ``FaissVectorIndex``."""

    chunk_key: str
    chunk_hash: str
    path: str
    qualified_name: str | None
    start_line: int
    end_line: int
    score: float


class FaissVectorIndex:
    """In-memory and on-disk FAISS ``IndexFlatIP`` index over L2-normalized chunk embeddings."""

    def __init__(
        self,
        model_name: str,
        dimension: int,
        index: Any,
        metadata: Sequence[IndexedChunkMeta],
    ) -> None:
        if int(index.ntotal) != len(metadata):
            raise ValueError(
                f"FAISS index vector count ({index.ntotal}) != metadata count ({len(metadata)})"
            )
        self._model_name = model_name
        self._dimension = dimension
        self._index = index
        self._metadata = tuple(metadata)

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def size(self) -> int:
        return len(self._metadata)

    @classmethod
    def build(
        cls,
        chunks: Sequence[ChunkSpec],
        embedder: EmbeddingAdapter,
        *,
        cache: EmbeddingCache | None = None,
    ) -> tuple[FaissVectorIndex, CacheStats]:
        """Build a FAISS ``IndexFlatIP`` index from ``chunks``, optionally using ``cache``."""
        index = faiss.IndexFlatIP(embedder.dimension)
        metadata = [
            IndexedChunkMeta(
                chunk_key=f"{c.path}:{c.start_line}-{c.end_line}:{idx}",
                chunk_hash=c.chunk_hash,
                path=c.path,
                qualified_name=c.qualified_name,
                start_line=c.start_line,
                end_line=c.end_line,
            )
            for idx, c in enumerate(chunks)
        ]

        if not chunks:
            return cls(embedder.model_name, embedder.dimension, index, ()), CacheStats(0, 0)

        if cache is not None:
            vectors, stats = cache.embed_chunks(embedder, chunks)
        else:
            vectors = embedder.embed_texts([c.contextual_text for c in chunks])
            stats = CacheStats(hits=0, misses=len(chunks))

        index.add(np.ascontiguousarray(vectors, dtype=np.float32))
        return cls(embedder.model_name, embedder.dimension, index, metadata), stats

    def search(
        self,
        query: str,
        embedder: EmbeddingAdapter,
        *,
        limit: int = 10,
    ) -> list[VectorHit]:
        """Search the index for top-``limit`` cosine-similar chunks."""
        if limit < 1:
            raise ValueError("limit must be >= 1")
        if embedder.model_name != self._model_name:
            raise ValueError(
                f"Embedder model {embedder.model_name!r} does not match index model "
                f"{self._model_name!r}"
            )
        if self.size == 0:
            return []

        q_vec = embedder.embed_query(query).reshape(1, -1)
        k = min(limit, self.size)
        scores, indices = self._index.search(np.ascontiguousarray(q_vec, dtype=np.float32), k)

        hits: list[VectorHit] = []
        for raw_score, raw_idx in zip(scores[0], indices[0], strict=True):
            idx = int(raw_idx)
            if idx < 0 or idx >= self.size:
                continue
            meta = self._metadata[idx]
            hits.append(
                VectorHit(
                    chunk_key=meta.chunk_key,
                    chunk_hash=meta.chunk_hash,
                    path=meta.path,
                    qualified_name=meta.qualified_name,
                    start_line=meta.start_line,
                    end_line=meta.end_line,
                    score=round(float(raw_score), 6),
                )
            )
        return hits

    def save(self, directory: Path) -> Path:
        """Persist the FAISS index and chunk metadata to ``directory``."""
        directory.mkdir(parents=True, exist_ok=True)
        index_path = directory / "index.faiss"
        meta_path = directory / "metadata.json"

        faiss.write_index(self._index, str(index_path))
        payload = {
            "model_name": self._model_name,
            "dimension": self._dimension,
            "chunks": [asdict(m) for m in self._metadata],
        }
        meta_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return index_path

    @classmethod
    def load(cls, directory: Path) -> FaissVectorIndex:
        """Reload a persisted ``FaissVectorIndex`` from ``directory``."""
        index_path = directory / "index.faiss"
        meta_path = directory / "metadata.json"
        if not index_path.is_file() or not meta_path.is_file():
            raise FileNotFoundError(f"Expected index.faiss and metadata.json in {directory}")

        index = faiss.read_index(str(index_path))
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        model_name = str(raw["model_name"])
        dimension = int(raw["dimension"])
        if int(index.d) != dimension:
            raise ValueError(
                f"FAISS index dimension ({index.d}) does not match metadata ({dimension})"
            )
        metadata = [
            IndexedChunkMeta(
                chunk_key=str(item["chunk_key"]),
                chunk_hash=str(item["chunk_hash"]),
                path=str(item["path"]),
                qualified_name=item["qualified_name"],
                start_line=int(item["start_line"]),
                end_line=int(item["end_line"]),
            )
            for item in raw["chunks"]
        ]
        return cls(model_name=model_name, dimension=dimension, index=index, metadata=metadata)

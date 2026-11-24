"""Unit tests for embedding adapters, on-disk cache, and FAISS vector index (step 24)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot
from plumbline.search import (
    BGE_SMALL_MODEL,
    MINILM_MODEL,
    UNIXCODER_MODEL,
    BgeSmallEmbedder,
    ChunkSpec,
    CodeEmbedder,
    EmbeddingAdapter,
    EmbeddingCache,
    FaissVectorIndex,
    FakeDeterministicEmbedder,
    MiniLMEmbedder,
    build_contextual_chunks,
    create_embedder,
)

PY_BASIC_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_basic"


def _build_py_basic_chunks() -> list[ChunkSpec]:
    report = scan_snapshot(PY_BASIC_ROOT, ScanLimits())
    registry = ParserRegistry([PythonTreeSitterParser()])
    results, _cov = parse_snapshot(PY_BASIC_ROOT, report.allowed, registry)
    parsed_by_path = {r.path: r for r in results}

    chunks: list[ChunkSpec] = []
    for af in report.allowed:
        raw = (PY_BASIC_ROOT / af.path).read_bytes().decode("utf-8", errors="replace")
        parsed = parsed_by_path.get(af.path)
        syms = parsed.symbols if parsed is not None else ()
        chunks.extend(build_contextual_chunks(af.path, raw, syms))
    return chunks


def test_embedding_adapters_factory_and_metadata_without_downloading() -> None:
    bge = create_embedder("bge-small-en-v1.5")
    minilm = create_embedder("all-MiniLM-L6-v2")
    code = create_embedder("unixcoder-base")
    fake = create_embedder("fake")

    assert isinstance(bge, BgeSmallEmbedder)
    assert bge.model_name == BGE_SMALL_MODEL
    assert bge.dimension == 384

    assert isinstance(minilm, MiniLMEmbedder)
    assert minilm.model_name == MINILM_MODEL
    assert minilm.dimension == 384

    assert isinstance(code, CodeEmbedder)
    assert code.model_name == UNIXCODER_MODEL
    assert code.dimension == 768

    assert isinstance(fake, FakeDeterministicEmbedder)
    assert isinstance(fake, EmbeddingAdapter)

    with pytest.raises(ValueError, match="Unknown embedder"):
        create_embedder("nonexistent-model")


def test_fake_embedder_is_deterministic_and_l2_normalized() -> None:
    emb1 = FakeDeterministicEmbedder(dimension=64)
    emb2 = FakeDeterministicEmbedder(dimension=64)

    m1 = emb1.embed_texts(["AuthService.login", "fetch_value async"])
    m2 = emb2.embed_texts(["AuthService.login", "fetch_value async"])

    assert m1.dtype == np.float32
    assert m1.shape == (2, 64)
    assert np.allclose(m1, m2)
    # Unit-norm vectors
    norms = np.linalg.norm(m1, axis=1)
    assert np.allclose(norms, np.ones(2, dtype=np.float32), atol=1e-5)


def test_embedding_cache_keys_by_chunk_hash_and_model_name(tmp_path: Path) -> None:
    chunks = _build_py_basic_chunks()
    assert len(chunks) >= 5

    cache = EmbeddingCache(tmp_path / "cache" / "embeddings.sqlite")
    try:
        emb_v1 = FakeDeterministicEmbedder(model_name="fake-v1", dimension=64)

        # First run: all misses -> embedder called once
        vecs_first, stats_first = cache.embed_chunks(emb_v1, chunks)
        assert stats_first.hits == 0
        assert stats_first.misses == len(chunks)
        assert emb_v1.embed_calls == 1
        assert emb_v1.texts_embedded == len(chunks)

        # Second run with same chunks + same model: 100% cache hits, embedder NOT called again
        vecs_second, stats_second = cache.embed_chunks(emb_v1, chunks)
        assert stats_second.hits == len(chunks)
        assert stats_second.misses == 0
        assert emb_v1.embed_calls == 1
        assert np.allclose(vecs_first, vecs_second)

        # Different model name -> cache misses (keyed by chunk_hash + model_name)
        emb_v2 = FakeDeterministicEmbedder(model_name="fake-v2", dimension=64)
        _vecs_v2, stats_v2 = cache.embed_chunks(emb_v2, chunks)
        assert stats_v2.hits == 0
        assert stats_v2.misses == len(chunks)
        assert emb_v2.embed_calls == 1
    finally:
        cache.close()


def test_faiss_index_builds_searches_saves_and_reloads_with_cache(tmp_path: Path) -> None:
    chunks = _build_py_basic_chunks()
    embedder = FakeDeterministicEmbedder(model_name="fake-faiss-test", dimension=64)
    cache = EmbeddingCache(tmp_path / "embeddings.sqlite")

    try:
        # Build 1 populates cache
        idx1, stats1 = FaissVectorIndex.build(chunks, embedder, cache=cache)
        assert idx1.size == len(chunks)
        assert stats1.hits == 0
        assert stats1.misses == len(chunks)

        # Build 2 hits cache 100%
        idx2, stats2 = FaissVectorIndex.build(chunks, embedder, cache=cache)
        assert idx2.size == len(chunks)
        assert stats2.hits == len(chunks)
        assert stats2.misses == 0

        # Search returns relevant defining symbol at top rank
        hits_before = idx1.search("AuthService login issue token username", embedder, limit=5)
        assert len(hits_before) == 5
        assert hits_before[0].qualified_name == "pkg.service.AuthService.login"
        assert hits_before[0].score > 0.0

        # Save to disk and reload
        save_dir = tmp_path / "faiss_store"
        saved_path = idx1.save(save_dir)
        assert saved_path.is_file()
        assert (save_dir / "metadata.json").is_file()

        reloaded = FaissVectorIndex.load(save_dir)
        assert reloaded.size == idx1.size
        assert reloaded.model_name == idx1.model_name
        assert reloaded.dimension == idx1.dimension

        hits_after = reloaded.search("AuthService login issue token username", embedder, limit=5)
        assert hits_after == hits_before

        # Model mismatch rejected on search
        other_embedder = FakeDeterministicEmbedder(model_name="other-model", dimension=64)
        with pytest.raises(ValueError, match="does not match index model"):
            reloaded.search("login", other_embedder)
    finally:
        cache.close()


def test_faiss_index_handles_empty_chunks_and_reload(tmp_path: Path) -> None:
    embedder = FakeDeterministicEmbedder(dimension=32)
    idx, stats = FaissVectorIndex.build([], embedder)
    assert idx.size == 0
    assert stats.hits == 0
    assert stats.misses == 0
    assert idx.search("anything", embedder, limit=5) == []

    save_dir = tmp_path / "empty_idx"
    idx.save(save_dir)
    reloaded = FaissVectorIndex.load(save_dir)
    assert reloaded.size == 0
    assert reloaded.search("anything", embedder, limit=5) == []

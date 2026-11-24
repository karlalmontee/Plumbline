"""Tests for hybrid retriever: symbol lookup, RRF, graph expansion, dedupe, budget, trace."""

from __future__ import annotations

from pathlib import Path

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn
from plumbline.db.store import Store
from plumbline.graph import build_revision_graph
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot
from plumbline.search import (
    ChunkSpec,
    FaissVectorIndex,
    FakeDeterministicEmbedder,
    HybridConfig,
    HybridRetriever,
    LexicalIndex,
    build_contextual_chunks,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
PY_BASIC_ROOT = REPO_ROOT / "fixtures" / "py_basic"
PY_CALLS_ROOT = REPO_ROOT / "fixtures" / "py_calls"


def _setup_retriever_on_dir(
    root: Path,
    *,
    config: HybridConfig | None = None,
) -> tuple[Store, int, HybridRetriever]:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)

    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/hybrid", display_name="owner/hybrid")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="d" * 40,
            parser_version="0.5.0",
            config_hash="cfg-hybrid",
        )
    )
    report = scan_snapshot(root, ScanLimits())
    store.save_files_atomic(
        rev.id,
        [
            FileIn(
                revision_id=rev.id,
                path=af.path,
                language=af.language,
                size_bytes=af.size_bytes,
                content_hash=af.content_hash,
            )
            for af in report.allowed
        ],
    )
    registry = ParserRegistry([PythonTreeSitterParser()])
    results, coverage = parse_snapshot(root, report.allowed, registry)
    edges = collect_revision_edges(results)
    store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in results})
    store.set_revision_parser_coverage(rev.id, coverage)
    persist_parsed_revision(store, rev.id, root, report.allowed, results, edges)

    parsed_by_path = {r.path: r for r in results}
    chunks: list[ChunkSpec] = []
    for af in report.allowed:
        raw = (root / af.path).read_bytes().decode("utf-8", errors="replace")
        parsed = parsed_by_path.get(af.path)
        syms = parsed.symbols if parsed is not None else ()
        chunks.extend(build_contextual_chunks(af.path, raw, syms))

    lex = LexicalIndex(conn)
    lex.index_chunks(rev.id, chunks)
    embedder = FakeDeterministicEmbedder(dimension=64)
    vec, _stats = FaissVectorIndex.build(chunks, embedder)
    graph = build_revision_graph(store, rev.id)

    retriever = HybridRetriever(
        revision_id=rev.id,
        chunks=chunks,
        lexical_index=lex,
        vector_index=vec,
        embedder=embedder,
        graph=graph,
        store=store,
        config=config,
    )
    return store, rev.id, retriever


def test_exact_identifier_overlap_dedupe_and_stored_trace() -> None:
    store, rev_id, retriever = _setup_retriever_on_dir(PY_BASIC_ROOT)

    res = retriever.retrieve("AuthService.login")
    assert res.hits
    assert res.hits[0].qualified_name == "pkg.service.AuthService.login"
    assert "symbol" in res.hits[0].reasons
    assert res.trace_id is not None

    # Overlapping enclosing class / nested helper in pkg/service.py should be deduplicated
    service_hits = [h for h in res.hits if h.path == "pkg/service.py"]
    for i, a in enumerate(service_hits):
        for b in service_hits[i + 1 :]:
            assert not (a.start_line <= b.end_line and b.start_line <= a.end_line)

    dropped_overlap = [c for c in res.trace.candidates if c.dropped_reason == "overlapping_span"]
    assert dropped_overlap, "Expected overlapping class/nested chunks to be dropped in trace"

    # Verify trace was persisted to SQLite
    stored = store.list_retrieval_traces(rev_id)
    assert len(stored) == 1
    assert stored[0]["id"] == res.trace_id
    assert stored[0]["query"] == "AuthService.login"
    assert stored[0]["trace"]["selected_count"] == len(res.hits)
    assert stored[0]["trace"]["total_candidates"] == len(res.trace.candidates)


def test_conceptual_query_fuses_lexical_and_semantic_via_rrf() -> None:
    _store, _rev_id, retriever = _setup_retriever_on_dir(PY_BASIC_ROOT)

    res = retriever.retrieve("refresh an existing token asynchronously")
    assert res.hits
    top = res.hits[0]
    assert top.qualified_name == "pkg.service.AuthService.refresh"
    assert "lexical" in top.reasons
    assert "semantic" in top.reasons


def test_ambiguous_symbol_name_surfaces_all_matching_definitions(tmp_path: Path) -> None:
    pkg = tmp_path / "ambig"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "billing.py").write_text(
        'def process(invoice_id: int) -> str:\n    """Process a billing invoice."""\n'
        '    return f"inv:{invoice_id}"\n',
        encoding="utf-8",
    )
    (pkg / "shipping.py").write_text(
        'def process(parcel_id: int) -> str:\n    """Process a shipping parcel."""\n'
        '    return f"pkg:{parcel_id}"\n',
        encoding="utf-8",
    )

    _store, _rev_id, retriever = _setup_retriever_on_dir(tmp_path)
    res = retriever.retrieve("process")
    qnames = [h.qualified_name for h in res.hits[:2]]
    assert set(qnames) == {"ambig.billing.process", "ambig.shipping.process"}
    assert all("symbol" in h.reasons for h in res.hits[:2])


def test_graph_expansion_adds_neighbours_with_decay_and_respects_token_budget() -> None:
    # Run on fixtures/py_calls which has CALLS, IMPORTS, and EXTENDS edges
    _store, _rev_id, retriever = _setup_retriever_on_dir(
        PY_CALLS_ROOT,
        config=HybridConfig(graph_depth=2, graph_seed_top_k=2, graph_decay=0.5, token_budget=2000),
    )

    res = retriever.retrieve("Child")
    assert res.hits
    graph_candidates = [c for c in res.trace.candidates if "graph_neighbour" in c.reasons]
    assert graph_candidates, "Expected graph expansion to surface callers/callees/bases"
    assert res.trace.max_graph_depth == 2

    # Enforce tight token budget: tokens_used <= budget and dropped_reason='token_budget' recorded
    _store2, _rev2, tight_retriever = _setup_retriever_on_dir(
        PY_BASIC_ROOT,
        config=HybridConfig(token_budget=120, limit=10),
    )
    tight_res = tight_retriever.retrieve("AuthService login refresh token fetch_value")
    assert tight_res.trace.tokens_used <= 120
    budget_drops = [c for c in tight_res.trace.candidates if c.dropped_reason == "token_budget"]
    assert budget_drops, "Expected candidates exceeding token_budget to be marked dropped"

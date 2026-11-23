"""Tests for the NetworkX file-level and symbol-level graph builder (step 16)."""

from __future__ import annotations

from pathlib import Path

import networkx as nx

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    Edge,
    EdgeIn,
    EdgeOrigin,
    EdgeType,
    FileIn,
    RepositoryIn,
    ResolutionMethod,
    RevisionIn,
    SymbolIn,
    SymbolKind,
)
from plumbline.db.store import Store
from plumbline.graph import (
    STRUCTURAL_EDGE_TYPES,
    build_graph_from_records,
    build_revision_graph,
)
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot

PY_CALLS_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_calls"


def _make_store_and_revision() -> tuple[Store, int]:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/graph", display_name="owner/graph")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="d" * 40,
            parser_version="0.3.0",
            config_hash="cfg-graph",
        )
    )
    return store, rev.id


def test_builds_symbol_and_file_graphs_for_all_structural_edge_types_preserving_provenance() -> (
    None
):
    store, rev_id = _make_store_and_revision()
    report = scan_snapshot(PY_CALLS_ROOT, ScanLimits())
    store.save_files_atomic(
        rev_id,
        [
            FileIn(
                revision_id=rev_id,
                path=af.path,
                language=af.language,
                size_bytes=af.size_bytes,
                content_hash=af.content_hash,
            )
            for af in report.allowed
        ],
    )
    registry = ParserRegistry([PythonTreeSitterParser()])
    results, coverage = parse_snapshot(PY_CALLS_ROOT, report.allowed, registry)
    edges = collect_revision_edges(results)
    store.update_file_parse_statuses(rev_id, {r.path: r.parse_status for r in results})
    store.set_revision_parser_coverage(rev_id, coverage)
    persist_parsed_revision(store, rev_id, PY_CALLS_ROOT, report.allowed, results, edges)

    rev_graph = build_revision_graph(store, rev_id)

    # All 5 non-route structural edge types exist in symbol_graph (ROUTES_TO is tested
    # separately against fixtures/py_routes in test_routes_extraction.py).
    sym_edge_types = {d["edge_type"] for d in rev_graph.symbol_edges()}
    assert sym_edge_types == STRUCTURAL_EDGE_TYPES - {EdgeType.ROUTES_TO}

    # Cross-file structural edge types exist in file_graph.
    file_edge_types = {d["edge_type"] for d in rev_graph.file_edges()}
    assert EdgeType.IMPORTS in file_edge_types
    assert EdgeType.CALLS in file_edge_types
    assert EdgeType.EXTENDS in file_edge_types
    assert EdgeType.REFERENCES in file_edge_types

    # Provenance (origin, resolution_method, confidence, evidence) is preserved on every edge.
    db_edges_by_id = {e.id: e for e in store.list_edges(rev_id)}
    assert rev_graph.symbol_graph.number_of_edges() == len(db_edges_by_id)
    for _u, _v, key, data in rev_graph.symbol_graph.edges(keys=True, data=True):
        db_edge = db_edges_by_id[key]
        assert data["edge_id"] == db_edge.id
        assert data["edge_type"] is db_edge.edge_type
        assert data["origin"] is db_edge.origin
        assert data["resolution_method"] == db_edge.resolution_method
        assert data["confidence"] == db_edge.confidence
        assert data["evidence_file_id"] == db_edge.evidence_file_id
        assert data["evidence_start"] == db_edge.evidence_start
        assert data["evidence_end"] == db_edge.evidence_end

    for _fu, _fv, key, data in rev_graph.file_graph.edges(keys=True, data=True):
        db_edge = db_edges_by_id[key]
        assert data["origin"] is db_edge.origin
        assert data["confidence"] == db_edge.confidence
        assert data["resolution_method"] == db_edge.resolution_method


def test_graph_handles_cycles_and_disconnected_components() -> None:
    store, rev_id = _make_store_and_revision()
    fa = store.add_file(
        FileIn(revision_id=rev_id, path="pkg/a.py", language="python", size_bytes=20)
    )
    fb = store.add_file(
        FileIn(revision_id=rev_id, path="pkg/b.py", language="python", size_bytes=20)
    )
    fc = store.add_file(
        FileIn(revision_id=rev_id, path="isolated/c.py", language="python", size_bytes=20)
    )

    sa = store.add_symbol(
        SymbolIn(
            file_id=fa.id,
            name="a",
            qualified_name="pkg.a",
            kind=SymbolKind.MODULE,
            start_line=1,
            end_line=5,
        )
    )
    sb = store.add_symbol(
        SymbolIn(
            file_id=fb.id,
            name="b",
            qualified_name="pkg.b",
            kind=SymbolKind.MODULE,
            start_line=1,
            end_line=5,
        )
    )
    sc = store.add_symbol(
        SymbolIn(
            file_id=fc.id,
            name="c",
            qualified_name="isolated.c",
            kind=SymbolKind.MODULE,
            start_line=1,
            end_line=5,
        )
    )

    # Mutual import cycle: pkg.a <-> pkg.b
    store.add_edge(
        EdgeIn(
            revision_id=rev_id,
            source_id=sa.id,
            target_id=sb.id,
            edge_type=EdgeType.IMPORTS,
            origin=EdgeOrigin.RESOLVER,
            resolution_method=ResolutionMethod.IMPORT_MAP,
            confidence=0.9,
            evidence_file_id=fa.id,
            evidence_start=1,
            evidence_end=1,
        )
    )
    store.add_edge(
        EdgeIn(
            revision_id=rev_id,
            source_id=sb.id,
            target_id=sa.id,
            edge_type=EdgeType.IMPORTS,
            origin=EdgeOrigin.RESOLVER,
            resolution_method=ResolutionMethod.IMPORT_MAP,
            confidence=0.9,
            evidence_file_id=fb.id,
            evidence_start=1,
            evidence_end=1,
        )
    )

    rev_graph = build_revision_graph(store, rev_id)

    # Strongly connected component of size 2 for the cycle, plus 1 isolated component.
    sccs = [
        comp for comp in nx.strongly_connected_components(rev_graph.file_graph) if len(comp) > 1
    ]
    assert sccs == [{"pkg/a.py", "pkg/b.py"}]

    weak_components = list(nx.weakly_connected_components(rev_graph.file_graph))
    assert len(weak_components) == 2
    assert {"isolated/c.py"} in weak_components
    assert rev_graph.symbol_graph.degree(sc.id) == 0


def test_graph_preserves_duplicate_symbols_without_collision() -> None:
    store, rev_id = _make_store_and_revision()
    f = store.add_file(
        FileIn(revision_id=rev_id, path="pkg/dup.py", language="python", size_bytes=60)
    )
    # Two definitions of the same qualified name in different conditional branches.
    s1 = store.add_symbol(
        SymbolIn(
            file_id=f.id,
            name="handler",
            qualified_name="pkg.dup.handler",
            kind=SymbolKind.FUNCTION,
            start_line=2,
            end_line=3,
        )
    )
    s2 = store.add_symbol(
        SymbolIn(
            file_id=f.id,
            name="handler",
            qualified_name="pkg.dup.handler",
            kind=SymbolKind.FUNCTION,
            start_line=5,
            end_line=6,
        )
    )

    rev_graph = build_revision_graph(store, rev_id)
    assert rev_graph.duplicate_qualified_names == ("pkg.dup.handler",)
    assert rev_graph.symbol_ids_for("pkg.dup.handler") == (s1.id, s2.id)
    assert rev_graph.symbol_graph.has_node(s1.id)
    assert rev_graph.symbol_graph.has_node(s2.id)
    assert rev_graph.symbol_graph.nodes[s1.id]["is_duplicate_qname"] is True
    assert rev_graph.symbol_graph.nodes[s2.id]["is_duplicate_qname"] is True


def test_graph_skips_edges_to_missing_targets_without_crashing() -> None:
    store, rev_id = _make_store_and_revision()
    f = store.add_file(
        FileIn(revision_id=rev_id, path="pkg/app.py", language="python", size_bytes=30)
    )
    s_valid = store.add_symbol(
        SymbolIn(
            file_id=f.id,
            name="run",
            qualified_name="pkg.app.run",
            kind=SymbolKind.FUNCTION,
            start_line=1,
            end_line=3,
        )
    )
    dangling_edge = Edge(
        id=999,
        revision_id=rev_id,
        source_id=s_valid.id,
        target_id=777777,  # missing target symbol ID
        edge_type=EdgeType.CALLS,
        origin=EdgeOrigin.RESOLVER,
        resolution_method=ResolutionMethod.LOCAL_SCOPE,
        confidence=0.95,
        evidence_file_id=f.id,
        evidence_start=2,
        evidence_end=2,
    )

    rev_graph = build_graph_from_records(
        revision_id=rev_id,
        files=[f],
        symbols=[s_valid],
        edges=[dangling_edge],
    )
    assert rev_graph.skipped_edge_ids == (999,)
    assert rev_graph.symbol_graph.number_of_nodes() == 1
    assert rev_graph.symbol_graph.number_of_edges() == 0

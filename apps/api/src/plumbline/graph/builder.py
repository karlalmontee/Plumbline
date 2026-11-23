"""Build file-level and symbol-level NetworkX dependency graphs from SQLite (step 16).

Uses ``nx.MultiDiGraph`` so multiple edges between the same endpoints (with distinct
``edge_type``, ``origin``, ``resolution_method``, ``confidence`` or evidence spans) are
never merged or lost.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

import networkx as nx

from plumbline.db.models import Edge, EdgeOrigin, EdgeType, File, Symbol
from plumbline.db.store import Store

STRUCTURAL_EDGE_TYPES: frozenset[EdgeType] = frozenset(
    {
        EdgeType.IMPORTS,
        EdgeType.DEFINES,
        EdgeType.CALLS,
        EdgeType.EXTENDS,
        EdgeType.ROUTES_TO,
        EdgeType.REFERENCES,
    }
)

HISTORY_EDGE_TYPES: frozenset[EdgeType] = frozenset({EdgeType.CO_CHANGES_WITH})


@dataclass(frozen=True, slots=True)
class RevisionGraph:
    """File-level and symbol-level ``nx.MultiDiGraph`` views for a single revision."""

    revision_id: int
    symbol_graph: nx.MultiDiGraph[int]
    file_graph: nx.MultiDiGraph[str]
    duplicate_qualified_names: tuple[str, ...]
    skipped_edge_ids: tuple[int, ...]
    _qname_to_ids: dict[str, tuple[int, ...]]

    def symbol_ids_for(self, qualified_name: str) -> tuple[int, ...]:
        """Return all symbol node IDs matching ``qualified_name`` (supports duplicates)."""
        return self._qname_to_ids.get(qualified_name, ())

    def symbol_edges(self, edge_type: EdgeType | None = None) -> list[dict[str, Any]]:
        """Return all edges in ``symbol_graph`` (optionally filtered by ``edge_type``)."""
        out: list[dict[str, Any]] = []
        for u, v, _k, data in self.symbol_graph.edges(keys=True, data=True):
            if edge_type is not None and data.get("edge_type") is not edge_type:
                continue
            out.append({"source": u, "target": v, **data})
        return out

    def file_edges(self, edge_type: EdgeType | None = None) -> list[dict[str, Any]]:
        """Return all edges in ``file_graph`` (optionally filtered by ``edge_type``)."""
        out: list[dict[str, Any]] = []
        for u, v, _k, data in self.file_graph.edges(keys=True, data=True):
            if edge_type is not None and data.get("edge_type") is not edge_type:
                continue
            out.append({"source": u, "target": v, **data})
        return out


def build_revision_graph(
    store: Store,
    revision_id: int,
    *,
    edge_types: Collection[EdgeType] | None = None,
    include_file_self_loops: bool = False,
) -> RevisionGraph:
    """Load files, symbols and edges for ``revision_id`` from ``store`` into NetworkX."""
    files = store.list_files(revision_id)
    symbols = store.list_symbols(revision_id)
    edges = store.list_edges(revision_id)
    return build_graph_from_records(
        revision_id=revision_id,
        files=files,
        symbols=symbols,
        edges=edges,
        edge_types=edge_types,
        include_file_self_loops=include_file_self_loops,
    )


def build_history_graph(
    store: Store,
    revision_id: int,
    *,
    include_file_self_loops: bool = False,
) -> RevisionGraph:
    """Build a graph containing ONLY historical ``CO_CHANGES_WITH`` edges for ``revision_id``.

    Kept strictly separate from ``build_revision_graph`` (which contains structural edges).
    """
    return build_revision_graph(
        store,
        revision_id,
        edge_types=HISTORY_EDGE_TYPES,
        include_file_self_loops=include_file_self_loops,
    )


def build_graph_from_records(
    revision_id: int,
    files: Sequence[File],
    symbols: Sequence[Symbol],
    edges: Sequence[Edge],
    *,
    edge_types: Collection[EdgeType] | None = None,
    include_file_self_loops: bool = False,
) -> RevisionGraph:
    """Construct symbol-level and file-level ``nx.MultiDiGraph`` instances from DB rows."""
    allowed_types = STRUCTURAL_EDGE_TYPES if edge_types is None else frozenset(edge_types)

    symbol_graph: nx.MultiDiGraph[int] = nx.MultiDiGraph(revision_id=revision_id, level="symbol")
    file_graph: nx.MultiDiGraph[str] = nx.MultiDiGraph(revision_id=revision_id, level="file")

    files_by_id: dict[int, File] = {}
    for f in files:
        files_by_id[f.id] = f
        if f.skip_reason is None:
            file_graph.add_node(
                f.path,
                file_id=f.id,
                path=f.path,
                language=f.language,
                size_bytes=f.size_bytes,
                parse_status=f.parse_status,
            )

    qname_counts = Counter(s.qualified_name for s in symbols)
    duplicates = tuple(sorted(q for q, c in qname_counts.items() if c > 1))
    qname_ids: dict[str, list[int]] = defaultdict(list)
    symbols_by_id: dict[int, Symbol] = {}

    for sym in symbols:
        file_row = files_by_id.get(sym.file_id)
        if file_row is None:
            continue
        symbols_by_id[sym.id] = sym
        qname_ids[sym.qualified_name].append(sym.id)
        if file_row.path not in file_graph:
            file_graph.add_node(
                file_row.path,
                file_id=file_row.id,
                path=file_row.path,
                language=file_row.language,
                size_bytes=file_row.size_bytes,
                parse_status=file_row.parse_status,
            )
        symbol_graph.add_node(
            sym.id,
            symbol_id=sym.id,
            file_id=sym.file_id,
            file_path=file_row.path,
            name=sym.name,
            qualified_name=sym.qualified_name,
            kind=sym.kind,
            start_line=sym.start_line,
            end_line=sym.end_line,
            signature=sym.signature,
            docstring=sym.docstring,
            is_duplicate_qname=qname_counts[sym.qualified_name] > 1,
        )

    skipped_edge_ids: list[int] = []
    for edge in edges:
        if edge.edge_type not in allowed_types:
            continue
        src_sym = symbols_by_id.get(edge.source_id)
        dst_sym = symbols_by_id.get(edge.target_id)
        if src_sym is None or dst_sym is None:
            skipped_edge_ids.append(edge.id)
            continue

        src_file = files_by_id[src_sym.file_id]
        dst_file = files_by_id[dst_sym.file_id]
        ev_file = files_by_id.get(edge.evidence_file_id) if edge.evidence_file_id else None

        edge_attrs: dict[str, Any] = {
            "edge_id": edge.id,
            "edge_type": edge.edge_type,
            "origin": edge.origin,
            "resolution_method": edge.resolution_method,
            "confidence": edge.confidence,
            "evidence_file_id": edge.evidence_file_id,
            "evidence_path": ev_file.path if ev_file is not None else None,
            "evidence_start": edge.evidence_start,
            "evidence_end": edge.evidence_end,
            "source_symbol_id": src_sym.id,
            "target_symbol_id": dst_sym.id,
            "source_qualified_name": src_sym.qualified_name,
            "target_qualified_name": dst_sym.qualified_name,
            "label": "historical" if edge.origin is EdgeOrigin.HISTORY else "structural",
        }
        symbol_graph.add_edge(src_sym.id, dst_sym.id, key=edge.id, **edge_attrs)

        if include_file_self_loops or src_file.path != dst_file.path:
            file_graph.add_edge(src_file.path, dst_file.path, key=edge.id, **edge_attrs)

    return RevisionGraph(
        revision_id=revision_id,
        symbol_graph=symbol_graph,
        file_graph=file_graph,
        duplicate_qualified_names=duplicates,
        skipped_edge_ids=tuple(skipped_edge_ids),
        _qname_to_ids={k: tuple(v) for k, v in qname_ids.items()},
    )

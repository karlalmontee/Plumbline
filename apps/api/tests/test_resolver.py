"""Tests for call extraction and name resolution with provenance (step 13).

Every ``ResolutionMethod`` has at least two dedicated passing test cases, and all
emitted edges are verified against the SQLite ``EdgeIn`` provenance constraints.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    EdgeIn,
    EdgeOrigin,
    EdgeType,
    FileIn,
    RepositoryIn,
    ResolutionMethod,
    RevisionIn,
    SymbolIn,
)
from plumbline.db.store import Store
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParseResult, PythonTreeSitterParser
from plumbline.resolver import CallResolver, ResolvedEdge

FIXTURE_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_calls"


def _load_fixture() -> tuple[list[ParseResult], CallResolver]:
    parser = PythonTreeSitterParser()
    report = scan_snapshot(FIXTURE_ROOT, ScanLimits())
    results = [
        parser.parse(af.path, (FIXTURE_ROOT / af.path).read_bytes())
        for af in report.allowed
        if af.language == "python"
    ]
    return results, CallResolver(results)


def _parse_files(files: dict[str, bytes]) -> CallResolver:
    parser = PythonTreeSitterParser()
    return CallResolver([parser.parse(path, src) for path, src in files.items()])


def _edge_index(edges: tuple[ResolvedEdge, ...]) -> dict[tuple[str, str], list[ResolvedEdge]]:
    idx: dict[tuple[str, str], list[ResolvedEdge]] = {}
    for e in edges:
        idx.setdefault((e.source_symbol, e.target_symbol), []).append(e)
    return idx


# ------------------------------------------------------------------ provenance guard


def test_resolved_edge_rejects_calls_without_resolver_method() -> None:
    with pytest.raises(ValueError, match="CALLS edges"):
        ResolvedEdge(
            source_symbol="a.f",
            target_symbol="a.g",
            edge_type=EdgeType.CALLS,
            origin=EdgeOrigin.HEURISTIC,
            resolution_method=ResolutionMethod.TEXTUAL,
            confidence=0.3,
            evidence_path="a.py",
            evidence_start=1,
            evidence_end=1,
        )
    with pytest.raises(ValueError, match="CALLS edges"):
        ResolvedEdge(
            source_symbol="a.f",
            target_symbol="a.g",
            edge_type=EdgeType.CALLS,
            origin=EdgeOrigin.RESOLVER,
            resolution_method=None,
            confidence=0.9,
            evidence_path="a.py",
            evidence_start=1,
            evidence_end=1,
        )


# ------------------------------------------------------------------ local_scope (2 tests)


def test_local_scope_same_file_sibling_call() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    edges = by_pair[("app.utils.build_report", "app.utils.clean_input")]
    assert len(edges) == 1
    assert edges[0].edge_type is EdgeType.CALLS
    assert edges[0].origin is EdgeOrigin.RESOLVER
    assert edges[0].resolution_method is ResolutionMethod.LOCAL_SCOPE
    assert edges[0].confidence >= 0.9


def test_local_scope_nested_function_and_recursion() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    nested = by_pair[("app.utils.build_report", "app.utils.build_report.wrap_line")]
    assert len(nested) == 1
    assert nested[0].edge_type is EdgeType.CALLS
    assert nested[0].resolution_method is ResolutionMethod.LOCAL_SCOPE

    rec_resolver = _parse_files(
        {"m.py": b"def fact(n: int) -> int:\n    return 1 if n <= 1 else n * fact(n - 1)\n"}
    )
    rec_edges = rec_resolver.resolve_all()
    assert len(rec_edges) == 1
    assert rec_edges[0].source_symbol == "m.fact"
    assert rec_edges[0].target_symbol == "m.fact"
    assert rec_edges[0].resolution_method is ResolutionMethod.LOCAL_SCOPE


# ------------------------------------------------------------------ import_map (2 tests)


def test_import_map_direct_from_import() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    edges = by_pair[("app.runner.run_import_map", "app.utils.clean_input")]
    assert len(edges) == 1
    assert edges[0].edge_type is EdgeType.CALLS
    assert edges[0].origin is EdgeOrigin.RESOLVER
    assert edges[0].resolution_method is ResolutionMethod.IMPORT_MAP


def test_import_map_aliased_from_import() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    edges = by_pair[("app.runner.run_import_map", "app.utils.build_report")]
    assert len(edges) == 1
    assert edges[0].edge_type is EdgeType.CALLS
    assert edges[0].origin is EdgeOrigin.RESOLVER
    assert edges[0].resolution_method is ResolutionMethod.IMPORT_MAP


# ------------------------------------------------------------------ module_attr (2 tests)


def test_module_attr_aliased_module_call() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    edges = by_pair[("app.runner.run_module_attr", "app.utils.clean_input")]
    assert len(edges) == 1
    assert edges[0].edge_type is EdgeType.CALLS
    assert edges[0].origin is EdgeOrigin.RESOLVER
    assert edges[0].resolution_method is ResolutionMethod.MODULE_ATTR


def test_module_attr_dotted_module_call() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    edges = by_pair[("app.runner.run_module_attr", "app.base.RootService")]
    assert len(edges) == 1
    assert edges[0].edge_type is EdgeType.CALLS
    assert edges[0].origin is EdgeOrigin.RESOLVER
    assert edges[0].resolution_method is ResolutionMethod.MODULE_ATTR


# ------------------------------------------------------------------ reexport (2 tests)


def test_reexport_direct_init_export() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    edges = by_pair[("app.runner.run_reexport", "app.utils.format_banner")]
    assert len(edges) == 1
    assert edges[0].edge_type is EdgeType.CALLS
    assert edges[0].origin is EdgeOrigin.RESOLVER
    assert edges[0].resolution_method is ResolutionMethod.REEXPORT


def test_reexport_aliased_init_export() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    edges = by_pair[("app.runner.run_reexport", "app.utils.compute_tax")]
    assert len(edges) == 1
    assert edges[0].edge_type is EdgeType.CALLS
    assert edges[0].origin is EdgeOrigin.RESOLVER
    assert edges[0].resolution_method is ResolutionMethod.REEXPORT


# ------------------------------------------------------------------ self_method (2 tests)


def test_self_method_instance_call() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    edges = by_pair[("app.service.OrderService.process", "app.service.OrderService.calculate")]
    assert len(edges) == 1
    assert edges[0].edge_type is EdgeType.CALLS
    assert edges[0].origin is EdgeOrigin.RESOLVER
    assert edges[0].resolution_method is ResolutionMethod.SELF_METHOD


def test_self_method_cls_classmethod_call() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    edges = by_pair[
        ("app.service.OrderService.make_default", "app.service.OrderService.default_currency")
    ]
    assert len(edges) == 1
    assert edges[0].edge_type is EdgeType.CALLS
    assert edges[0].origin is EdgeOrigin.RESOLVER
    assert edges[0].resolution_method is ResolutionMethod.SELF_METHOD


# ------------------------------------------------------------------ inheritance (3 tests)


def test_inheritance_direct_base_and_super_call() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    val_edges = by_pair[("app.service.OrderService.process", "app.base.BaseService.validate")]
    assert len(val_edges) == 1
    assert val_edges[0].edge_type is EdgeType.CALLS
    assert val_edges[0].origin is EdgeOrigin.RESOLVER
    assert val_edges[0].resolution_method is ResolutionMethod.INHERITANCE

    sup_edges = by_pair[("app.service.OrderService.process", "app.base.BaseService.describe")]
    assert len(sup_edges) == 1
    assert sup_edges[0].edge_type is EdgeType.CALLS
    assert sup_edges[0].resolution_method is ResolutionMethod.INHERITANCE


def test_inheritance_transitive_grandparent_and_classmethod() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    audit_edges = by_pair[("app.service.OrderService.process", "app.base.RootService.audit")]
    assert len(audit_edges) == 1
    assert audit_edges[0].edge_type is EdgeType.CALLS
    assert audit_edges[0].resolution_method is ResolutionMethod.INHERITANCE

    cls_edges = by_pair[("app.service.OrderService.make_default", "app.base.RootService.from_env")]
    assert len(cls_edges) == 1
    assert cls_edges[0].edge_type is EdgeType.CALLS
    assert cls_edges[0].resolution_method is ResolutionMethod.INHERITANCE


def test_inheritance_extends_edges_and_cycle_guard() -> None:
    _, resolver = _load_fixture()
    extends = {(e.source_symbol, e.target_symbol) for e in resolver.resolve_extends()}
    assert ("app.service.OrderService", "app.base.BaseService") in extends
    assert ("app.base.BaseService", "app.base.RootService") in extends

    # Cyclic base classes must not loop infinitely.
    cyc_resolver = _parse_files(
        {
            "cyc.py": (
                b"class A(B):\n    def f(self):\n        self.missing()\nclass B(A):\n    pass\n"
            )
        }
    )
    assert cyc_resolver.resolve_all() == ()


# ------------------------------------------------------------------ textual (2 tests)


def test_textual_unresolved_calls_emit_references_never_calls() -> None:
    _, resolver = _load_fixture()
    by_pair = _edge_index(resolver.resolve_all())

    hook_edges = by_pair[("app.runner.run_untyped_plugins", "app.plugins.special_hook")]
    assert len(hook_edges) == 1
    assert hook_edges[0].edge_type is EdgeType.REFERENCES
    assert hook_edges[0].origin is EdgeOrigin.HEURISTIC
    assert hook_edges[0].resolution_method is ResolutionMethod.TEXTUAL

    disp_edges = by_pair[("app.runner.run_untyped_plugins", "app.plugins.custom_dispatch")]
    assert len(disp_edges) == 1
    assert disp_edges[0].edge_type is EdgeType.REFERENCES
    assert disp_edges[0].origin is EdgeOrigin.HEURISTIC
    assert disp_edges[0].resolution_method is ResolutionMethod.TEXTUAL


def test_textual_ignores_builtins_and_does_not_create_calls() -> None:
    resolver = _parse_files(
        {
            "a.py": b"def strip(x):\n    return x\n",
            "b.py": b"def work(s: str) -> int:\n    return len(s.strip())\n",
        }
    )
    assert resolver.resolve_all() == ()


# ------------------------------------------------------------------ end-to-end invariant + DB


def test_all_fixture_edges_satisfy_invariant_and_sqlite_constraints() -> None:
    results, resolver = _load_fixture()
    all_edges = resolver.resolve_all() + resolver.resolve_extends()

    # Every single CALLS edge has origin=resolver and a non-textual resolution method.
    calls = [e for e in all_edges if e.edge_type is EdgeType.CALLS]
    assert len(calls) >= 10
    for edge in calls:
        assert edge.origin is EdgeOrigin.RESOLVER
        assert edge.resolution_method is not None
        assert edge.resolution_method is not ResolutionMethod.TEXTUAL

    # Persist all files, symbols, and resolved edges into SQLite to prove DB constraints pass.
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/calls", display_name="owner/calls")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="c" * 40,
            parser_version="0.2.0",
            config_hash="cfg-calls",
        )
    )

    file_ids: dict[str, int] = {}
    symbol_ids: dict[str, int] = {}
    for res in results:
        f_row = store.add_file(
            FileIn(
                revision_id=rev.id,
                path=res.path,
                language=res.language,
                size_bytes=100,
                parse_status=res.parse_status,
            )
        )
        file_ids[res.path] = f_row.id
        for sym in res.symbols:
            s_row = store.add_symbol(
                SymbolIn(
                    file_id=f_row.id,
                    name=sym.name,
                    qualified_name=sym.qualified_name,
                    kind=sym.kind,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    signature=sym.signature,
                    docstring=sym.docstring,
                )
            )
            symbol_ids[sym.qualified_name] = s_row.id

    for edge in all_edges:
        store.add_edge(
            EdgeIn(
                revision_id=rev.id,
                source_id=symbol_ids[edge.source_symbol],
                target_id=symbol_ids[edge.target_symbol],
                edge_type=edge.edge_type,
                origin=edge.origin,
                resolution_method=edge.resolution_method,
                confidence=edge.confidence,
                evidence_file_id=file_ids[edge.evidence_path],
                evidence_start=edge.evidence_start,
                evidence_end=edge.evidence_end,
            )
        )

    stored_calls = store.list_edges(rev.id, EdgeType.CALLS)
    stored_refs = store.list_edges(rev.id, EdgeType.REFERENCES)
    stored_extends = store.list_edges(rev.id, EdgeType.EXTENDS)
    assert len(stored_calls) == len(calls)
    assert len(stored_refs) == 2
    assert len(stored_extends) == 2

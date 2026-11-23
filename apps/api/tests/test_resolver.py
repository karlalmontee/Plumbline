"""Tests for call extraction and name resolution with provenance (step 13)."""

from __future__ import annotations

import pytest

from plumbline.db.models import EdgeOrigin, EdgeType, ResolutionMethod
from plumbline.parser import PythonTreeSitterParser
from plumbline.resolver import CallResolver, ResolvedEdge


def _parse_files(files: dict[str, bytes]) -> CallResolver:
    parser = PythonTreeSitterParser()
    results = [parser.parse(path, src) for path, src in files.items()]
    return CallResolver(results)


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


def test_local_scope_and_import_map_and_module_attr_and_reexport() -> None:
    resolver = _parse_files(
        {
            "pkg/__init__.py": b"from .helpers import format_name as fmt\n",
            "pkg/helpers.py": (
                b"def format_name(s: str) -> str:\n"
                b"    return s.strip()\n"
                b"\n"
                b"def normalize(s: str) -> str:\n"
                b"    return format_name(s)\n"
            ),
            "pkg/app.py": (
                b"import pkg.helpers as h\n"
                b"from pkg import fmt\n"
                b"from pkg.helpers import normalize as norm\n"
                b"\n"
                b"def run(x: str) -> str:\n"
                b"    a = norm(x)\n"
                b"    b = h.format_name(a)\n"
                b"    return fmt(b)\n"
            ),
        }
    )
    edges = resolver.resolve_all()
    by_pair = {(e.source_symbol, e.target_symbol, e.resolution_method): e for e in edges}

    # local_scope
    e_local = by_pair[
        ("pkg.helpers.normalize", "pkg.helpers.format_name", ResolutionMethod.LOCAL_SCOPE)
    ]
    assert e_local.edge_type is EdgeType.CALLS
    assert e_local.origin is EdgeOrigin.RESOLVER

    # import_map (aliased)
    e_imp = by_pair[("pkg.app.run", "pkg.helpers.normalize", ResolutionMethod.IMPORT_MAP)]
    assert e_imp.edge_type is EdgeType.CALLS
    assert e_imp.origin is EdgeOrigin.RESOLVER

    # module_attr (aliased module)
    e_mod = by_pair[("pkg.app.run", "pkg.helpers.format_name", ResolutionMethod.MODULE_ATTR)]
    assert e_mod.edge_type is EdgeType.CALLS
    assert e_mod.origin is EdgeOrigin.RESOLVER

    # reexport (through pkg/__init__.py)
    e_reexp = by_pair[("pkg.app.run", "pkg.helpers.format_name", ResolutionMethod.REEXPORT)]
    assert e_reexp.edge_type is EdgeType.CALLS
    assert e_reexp.origin is EdgeOrigin.RESOLVER


def test_unresolved_name_becomes_references_never_calls() -> None:
    resolver = _parse_files(
        {
            "pkg/target.py": b"def special_compute(x: int) -> int:\n    return x + 1\n",
            "pkg/caller.py": b"def go(obj) -> int:\n    return obj.special_compute(1)\n",
        }
    )
    edges = resolver.resolve_all()
    assert len(edges) == 1
    edge = edges[0]
    assert edge.source_symbol == "pkg.caller.go"
    assert edge.target_symbol == "pkg.target.special_compute"
    assert edge.edge_type is EdgeType.REFERENCES
    assert edge.origin is EdgeOrigin.HEURISTIC
    assert edge.resolution_method is ResolutionMethod.TEXTUAL

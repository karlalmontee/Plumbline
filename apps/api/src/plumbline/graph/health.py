"""Architecture health metrics, module map, entry points, and capped graph views (step 17).

Implements Spec Section 8 deterministically without any LLM:
  - Import cycles: strongly connected components (size > 1) in the module import graph,
    with members and shortest cycle path.
  - Coupling: fan-in (Ca), fan-out (Ce), and instability I = Ce / (Ca + Ce) per module
    and per package, plus Stability Dependency Principle (SDP) flags.
  - Module map and entry points (__main__, CLI definitions, framework app objects, routes).
  - Level-filtered (file / module / symbol) graph serialization with a deterministic node cap.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Literal

import networkx as nx

from plumbline.db.models import (
    Chunk,
    EdgeOrigin,
    EdgeType,
    File,
    ParseStatus,
    ResolutionMethod,
    Symbol,
    SymbolKind,
)
from plumbline.db.store import Store
from plumbline.graph.builder import RevisionGraph, build_revision_graph
from plumbline.parser.python_parser import module_name_from_path

GraphLevel = Literal["file", "module", "symbol"]
EntryPointKind = Literal["main", "cli", "framework_app", "route"]

_MAIN_GUARD_RE = re.compile(r"""if\s+__name__\s*==\s*['"]__main__['"]\s*:""")
_CLI_CALL_RE = re.compile(
    r"""\b(?:argparse\.ArgumentParser|ArgumentParser|typer\.Typer|click\.command|click\.group)\s*\("""
)
_FRAMEWORK_APP_RE = re.compile(r"""\b(?:FastAPI|Flask|Starlette|Sanic|Bottle|Falcon)\s*\(""")
_CLI_DECORATOR_RE = re.compile(r"""^@(?:[\w.]+\.)?(?:command|group)\b""")
_ROUTE_DECORATOR_RE = re.compile(
    r"""^@(?:[\w.]+\.)?(?:get|post|put|delete|patch|options|head|route|api_route|websocket)\b"""
)

_DEPENDENCY_EDGE_TYPES: frozenset[EdgeType] = frozenset(
    {
        EdgeType.IMPORTS,
        EdgeType.CALLS,
        EdgeType.EXTENDS,
        EdgeType.ROUTES_TO,
    }
)


@dataclass(frozen=True, slots=True)
class ImportCycle:
    """A strongly connected component of size > 1 in the module import graph."""

    members: tuple[str, ...]
    shortest_cycle: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ModuleCoupling:
    """Per-module fan-in (Ca), fan-out (Ce), and instability I = Ce / (Ca + Ce)."""

    module_name: str
    path: str
    package: str
    fan_in: int
    fan_out: int
    instability: float


@dataclass(frozen=True, slots=True)
class PackageCoupling:
    """Per-package aggregated fan-in, fan-out, and instability."""

    package: str
    module_count: int
    fan_in: int
    fan_out: int
    instability: float


@dataclass(frozen=True, slots=True)
class StabilityViolation:
    """A stable module depending on a significantly more unstable module."""

    source_module: str
    target_module: str
    source_instability: float
    target_instability: float


@dataclass(frozen=True, slots=True)
class EntryPoint:
    """A detected execution entry point in the repository."""

    kind: EntryPointKind
    module_name: str
    path: str
    symbol_id: int | None
    qualified_name: str
    start_line: int
    end_line: int
    reason: str


@dataclass(frozen=True, slots=True)
class ModuleSummary:
    """Summary of a single module for the revision overview module map."""

    module_name: str
    path: str
    package: str
    language: str | None
    parse_status: ParseStatus | None
    symbol_count: int
    class_count: int
    function_count: int
    method_count: int
    imports: tuple[str, ...]
    imported_by: tuple[str, ...]
    docstring: str | None


@dataclass(frozen=True, slots=True)
class ArchitectureHealth:
    """Complete deterministic architecture health report for a revision."""

    revision_id: int
    module_count: int
    cycles: tuple[ImportCycle, ...]
    modules: tuple[ModuleCoupling, ...]
    packages: tuple[PackageCoupling, ...]
    stability_violations: tuple[StabilityViolation, ...]
    entry_points: tuple[EntryPoint, ...]


@dataclass(frozen=True, slots=True)
class RevisionOverview:
    """High-level structural summary, module map, and entry points for a revision."""

    revision_id: int
    file_count: int
    symbol_count: int
    edge_count: int
    languages: dict[str, int]
    edge_counts_by_type: dict[str, int]
    modules: tuple[ModuleSummary, ...]
    entry_points: tuple[EntryPoint, ...]


@dataclass(frozen=True, slots=True)
class GraphViewNode:
    """A serialized node in a level-filtered graph response."""

    id: str
    label: str
    level: GraphLevel
    path: str | None = None
    module_name: str | None = None
    kind: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    fan_in: int = 0
    fan_out: int = 0


@dataclass(frozen=True, slots=True)
class GraphViewEdge:
    """A serialized provenance-preserving edge in a level-filtered graph response."""

    id: int
    source: str
    target: str
    edge_type: EdgeType
    origin: EdgeOrigin
    resolution_method: ResolutionMethod | None
    confidence: float
    evidence_path: str | None
    evidence_start: int | None
    evidence_end: int | None


@dataclass(frozen=True, slots=True)
class GraphView:
    """Capped, level-filtered graph view ready for API serialization."""

    revision_id: int
    level: GraphLevel
    node_cap: int
    total_nodes: int
    total_edges: int
    truncated: bool
    nodes: tuple[GraphViewNode, ...]
    edges: tuple[GraphViewEdge, ...]


def _package_of(module_name: str, path: str) -> str:
    if "/" not in path:
        return "(root)"
    return module_name.split(".", 1)[0]


def _instability(fan_in: int, fan_out: int) -> float:
    total = fan_in + fan_out
    return 0.0 if total == 0 else round(fan_out / total, 4)


def _shortest_cycle_in_scc(graph: nx.DiGraph[str], members: tuple[str, ...]) -> tuple[str, ...]:
    """Find the shortest simple directed cycle inside an SCC deterministically."""
    sub = graph.subgraph(members)
    best: list[str] | None = None
    for start in members:
        for succ in sorted(sub.successors(start)):
            try:
                path: list[str] = list(nx.shortest_path(sub, succ, start))
            except nx.NetworkXNoPath:
                continue
            candidate = [start, *path]
            if best is None or len(candidate) < len(best):
                best = candidate
    return tuple(best) if best is not None else (*members, members[0])


def _module_info_from_db(
    files: list[File],
    symbols: list[Symbol],
) -> tuple[dict[str, str], dict[int, str], dict[str, Symbol]]:
    """Return ``(path_to_module, file_id_to_module, module_symbol_by_name)``."""
    path_to_mod: dict[str, str] = {}
    file_id_to_mod: dict[int, str] = {}
    mod_sym_by_name: dict[str, Symbol] = {}

    files_by_id = {f.id: f for f in files}
    for sym in symbols:
        if sym.kind is SymbolKind.MODULE:
            f = files_by_id.get(sym.file_id)
            if f is not None and f.skip_reason is None:
                path_to_mod[f.path] = sym.qualified_name
                file_id_to_mod[f.id] = sym.qualified_name
                mod_sym_by_name[sym.qualified_name] = sym

    for f in files:
        if f.skip_reason is None and f.language == "python" and f.path not in path_to_mod:
            mod = module_name_from_path(f.path)
            path_to_mod[f.path] = mod
            file_id_to_mod[f.id] = mod

    return path_to_mod, file_id_to_mod, mod_sym_by_name


def detect_entry_points(
    files: list[File],
    symbols: list[Symbol],
    chunks: list[Chunk],
) -> tuple[EntryPoint, ...]:
    """Detect ``__main__``, CLI definitions, framework app objects, and route handlers."""
    files_by_id = {f.id: f for f in files if f.skip_reason is None}
    path_to_mod, file_id_to_mod, mod_sym_by_name = _module_info_from_db(files, symbols)

    chunks_by_file: dict[int, list[Chunk]] = defaultdict(list)
    chunks_by_symbol: dict[int, list[Chunk]] = defaultdict(list)
    for ch in chunks:
        chunks_by_file[ch.file_id].append(ch)
        if ch.symbol_id is not None:
            chunks_by_symbol[ch.symbol_id].append(ch)

    found: list[EntryPoint] = []
    seen_keys: set[tuple[str, str, int]] = set()

    def _add(ep: EntryPoint) -> None:
        key = (ep.kind, ep.qualified_name, ep.start_line)
        if key not in seen_keys:
            seen_keys.add(key)
            found.append(ep)

    # 1. File-level __main__.py, if __name__ == "__main__", CLI, and framework app instances.
    for f in sorted(files_by_id.values(), key=lambda x: x.path):
        if f.language != "python":
            continue
        mod_name = path_to_mod.get(f.path, module_name_from_path(f.path))
        mod_sym = mod_sym_by_name.get(mod_name)
        mod_sym_id = mod_sym.id if mod_sym is not None else None
        mod_end_line = mod_sym.end_line if mod_sym is not None else 1

        basename = f.path.rsplit("/", 1)[-1]
        if basename == "__main__.py":
            _add(
                EntryPoint(
                    kind="main",
                    module_name=mod_name,
                    path=f.path,
                    symbol_id=mod_sym_id,
                    qualified_name=mod_name,
                    start_line=1,
                    end_line=mod_end_line,
                    reason="__main__.py package entry module",
                )
            )

        file_text = "\n".join(c.text for c in chunks_by_file.get(f.id, ()))
        if _MAIN_GUARD_RE.search(file_text):
            _add(
                EntryPoint(
                    kind="main",
                    module_name=mod_name,
                    path=f.path,
                    symbol_id=mod_sym_id,
                    qualified_name=mod_name,
                    start_line=1,
                    end_line=mod_end_line,
                    reason="if __name__ == '__main__' guard",
                )
            )
        if _FRAMEWORK_APP_RE.search(file_text):
            _add(
                EntryPoint(
                    kind="framework_app",
                    module_name=mod_name,
                    path=f.path,
                    symbol_id=mod_sym_id,
                    qualified_name=mod_name,
                    start_line=1,
                    end_line=mod_end_line,
                    reason="Framework application instance (FastAPI/Flask/Starlette)",
                )
            )
        if _CLI_CALL_RE.search(file_text):
            _add(
                EntryPoint(
                    kind="cli",
                    module_name=mod_name,
                    path=f.path,
                    symbol_id=mod_sym_id,
                    qualified_name=mod_name,
                    start_line=1,
                    end_line=mod_end_line,
                    reason="CLI parser/application definition (argparse/click/typer)",
                )
            )

    # 2. Symbol-level entry points (main(), create_app(), CLI commands, route handlers).
    for sym in sorted(symbols, key=lambda s: (s.file_id, s.start_line, s.id)):
        if sym.kind is SymbolKind.MODULE:
            continue
        f_row = files_by_id.get(sym.file_id)
        if f_row is None:
            continue
        mod_name = file_id_to_mod.get(f_row.id, module_name_from_path(f_row.path))
        sym_text = "\n".join(c.text for c in chunks_by_symbol.get(sym.id, ()))
        first_lines = [line.strip() for line in sym_text.splitlines() if line.strip()]
        decorator_lines = [line for line in first_lines if line.startswith("@")]

        if sym.kind is SymbolKind.FUNCTION and sym.name in ("create_app", "make_app", "build_app"):
            _add(
                EntryPoint(
                    kind="framework_app",
                    module_name=mod_name,
                    path=f_row.path,
                    symbol_id=sym.id,
                    qualified_name=sym.qualified_name,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    reason=f"Application factory function {sym.name}()",
                )
            )
        elif sym.kind is SymbolKind.FUNCTION and sym.name in ("main", "cli", "run_cli"):
            basename = f_row.path.rsplit("/", 1)[-1]
            kind: EntryPointKind = "cli" if ("cli" in basename or sym.name != "main") else "main"
            _add(
                EntryPoint(
                    kind=kind,
                    module_name=mod_name,
                    path=f_row.path,
                    symbol_id=sym.id,
                    qualified_name=sym.qualified_name,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    reason=f"Top-level entry function {sym.name}()",
                )
            )

        for dec in decorator_lines:
            if _CLI_DECORATOR_RE.search(dec):
                _add(
                    EntryPoint(
                        kind="cli",
                        module_name=mod_name,
                        path=f_row.path,
                        symbol_id=sym.id,
                        qualified_name=sym.qualified_name,
                        start_line=sym.start_line,
                        end_line=sym.end_line,
                        reason=f"CLI command decorator {dec}",
                    )
                )
            elif _ROUTE_DECORATOR_RE.search(dec):
                _add(
                    EntryPoint(
                        kind="route",
                        module_name=mod_name,
                        path=f_row.path,
                        symbol_id=sym.id,
                        qualified_name=sym.qualified_name,
                        start_line=sym.start_line,
                        end_line=sym.end_line,
                        reason=f"Route handler decorator {dec}",
                    )
                )

    return tuple(found)


def compute_architecture_health(
    store: Store,
    revision_id: int,
    *,
    rev_graph: RevisionGraph | None = None,
) -> ArchitectureHealth:
    """Compute import cycles (SCCs), coupling, instability, and entry points for ``revision_id``."""
    graph = rev_graph or build_revision_graph(store, revision_id)
    files = store.list_files(revision_id)
    symbols = store.list_symbols(revision_id)
    chunks = store.list_chunks(revision_id)

    path_to_mod, _file_id_to_mod, _mod_syms = _module_info_from_db(files, symbols)
    mod_to_path = {mod: path for path, mod in path_to_mod.items()}

    import_graph: nx.DiGraph[str] = nx.DiGraph()
    dep_graph: nx.DiGraph[str] = nx.DiGraph()
    for mod in sorted(mod_to_path):
        import_graph.add_node(mod)
        dep_graph.add_node(mod)

    for u_path, v_path, _k, data in graph.file_graph.edges(keys=True, data=True):
        u_mod = path_to_mod.get(u_path)
        v_mod = path_to_mod.get(v_path)
        if u_mod is None or v_mod is None or u_mod == v_mod:
            continue
        edge_type: EdgeType = data["edge_type"]
        if edge_type is EdgeType.IMPORTS:
            import_graph.add_edge(u_mod, v_mod)
        if edge_type in _DEPENDENCY_EDGE_TYPES:
            dep_graph.add_edge(u_mod, v_mod)

    # 1. Import cycles (SCCs of size > 1 in the module import graph).
    cycles: list[ImportCycle] = []
    for comp in nx.strongly_connected_components(import_graph):
        if len(comp) > 1:
            members = tuple(sorted(comp))
            shortest = _shortest_cycle_in_scc(import_graph, members)
            cycles.append(ImportCycle(members=members, shortest_cycle=shortest))
    cycles.sort(key=lambda c: c.members)

    # 2. Per-module fan-in (Ca), fan-out (Ce), and instability.
    module_metrics: list[ModuleCoupling] = []
    instability_by_mod: dict[str, float] = {}
    pkg_mods: dict[str, list[str]] = defaultdict(list)

    for mod in sorted(mod_to_path):
        path = mod_to_path[mod]
        pkg = _package_of(mod, path)
        pkg_mods[pkg].append(mod)
        ca = int(dep_graph.in_degree(mod))
        ce = int(dep_graph.out_degree(mod))
        inst = _instability(ca, ce)
        instability_by_mod[mod] = inst
        module_metrics.append(
            ModuleCoupling(
                module_name=mod,
                path=path,
                package=pkg,
                fan_in=ca,
                fan_out=ce,
                instability=inst,
            )
        )

    # 3. Per-package coupling (cross-package dependencies).
    package_metrics: list[PackageCoupling] = []
    mod_to_pkg = {m.module_name: m.package for m in module_metrics}
    pkg_in: dict[str, set[str]] = defaultdict(set)
    pkg_out: dict[str, set[str]] = defaultdict(set)
    for u_mod, v_mod in dep_graph.edges():
        u_pkg = mod_to_pkg[u_mod]
        v_pkg = mod_to_pkg[v_mod]
        if u_pkg != v_pkg:
            pkg_out[u_pkg].add(v_pkg)
            pkg_in[v_pkg].add(u_pkg)

    for pkg in sorted(pkg_mods):
        p_ca = len(pkg_in[pkg])
        p_ce = len(pkg_out[pkg])
        package_metrics.append(
            PackageCoupling(
                package=pkg,
                module_count=len(pkg_mods[pkg]),
                fan_in=p_ca,
                fan_out=p_ce,
                instability=_instability(p_ca, p_ce),
            )
        )

    # 4. Flag stable modules depending on unstable ones.
    violations: list[StabilityViolation] = []
    for u_mod, v_mod in sorted(dep_graph.edges()):
        u_inst = instability_by_mod[u_mod]
        v_inst = instability_by_mod[v_mod]
        if u_inst < v_inst:
            violations.append(
                StabilityViolation(
                    source_module=u_mod,
                    target_module=v_mod,
                    source_instability=u_inst,
                    target_instability=v_inst,
                )
            )

    entry_points = detect_entry_points(files, symbols, chunks)
    return ArchitectureHealth(
        revision_id=revision_id,
        module_count=len(module_metrics),
        cycles=tuple(cycles),
        modules=tuple(module_metrics),
        packages=tuple(package_metrics),
        stability_violations=tuple(violations),
        entry_points=entry_points,
    )


def build_revision_overview(
    store: Store,
    revision_id: int,
    *,
    rev_graph: RevisionGraph | None = None,
) -> RevisionOverview:
    """Build the revision overview including module map and detected entry points."""
    graph = rev_graph or build_revision_graph(store, revision_id)
    files = store.list_files(revision_id)
    symbols = store.list_symbols(revision_id)
    edges = store.list_edges(revision_id)
    chunks = store.list_chunks(revision_id)

    allowed_files = [f for f in files if f.skip_reason is None]
    lang_counts: Counter[str] = Counter(f.language or "unknown" for f in allowed_files)
    edge_counts: Counter[str] = Counter(e.edge_type.value for e in edges)

    path_to_mod, _file_id_to_mod, mod_syms = _module_info_from_db(files, symbols)
    files_by_path = {f.path: f for f in allowed_files}

    syms_by_file: dict[int, list[Symbol]] = defaultdict(list)
    for sym in symbols:
        syms_by_file[sym.file_id].append(sym)

    outgoing_mods: dict[str, set[str]] = defaultdict(set)
    incoming_mods: dict[str, set[str]] = defaultdict(set)
    for u_path, v_path, _k, data in graph.file_graph.edges(keys=True, data=True):
        if data["edge_type"] not in _DEPENDENCY_EDGE_TYPES:
            continue
        u_mod = path_to_mod.get(u_path)
        v_mod = path_to_mod.get(v_path)
        if u_mod and v_mod and u_mod != v_mod:
            outgoing_mods[u_mod].add(v_mod)
            incoming_mods[v_mod].add(u_mod)

    modules: list[ModuleSummary] = []
    for path, mod_name in sorted(path_to_mod.items(), key=lambda item: item[1]):
        f_row = files_by_path[path]
        file_syms = syms_by_file.get(f_row.id, [])
        non_mod = [s for s in file_syms if s.kind is not SymbolKind.MODULE]
        mod_sym = mod_syms.get(mod_name)
        modules.append(
            ModuleSummary(
                module_name=mod_name,
                path=path,
                package=_package_of(mod_name, path),
                language=f_row.language,
                parse_status=f_row.parse_status,
                symbol_count=len(non_mod),
                class_count=sum(1 for s in non_mod if s.kind is SymbolKind.CLASS),
                function_count=sum(1 for s in non_mod if s.kind is SymbolKind.FUNCTION),
                method_count=sum(1 for s in non_mod if s.kind is SymbolKind.METHOD),
                imports=tuple(sorted(outgoing_mods[mod_name])),
                imported_by=tuple(sorted(incoming_mods[mod_name])),
                docstring=mod_sym.docstring if mod_sym is not None else None,
            )
        )

    entry_points = detect_entry_points(files, symbols, chunks)
    return RevisionOverview(
        revision_id=revision_id,
        file_count=len(allowed_files),
        symbol_count=len(symbols),
        edge_count=len(edges),
        languages=dict(sorted(lang_counts.items())),
        edge_counts_by_type=dict(sorted(edge_counts.items())),
        modules=tuple(modules),
        entry_points=entry_points,
    )


def build_graph_view(
    store: Store,
    revision_id: int,
    *,
    level: GraphLevel = "module",
    max_nodes: int = 200,
    rev_graph: RevisionGraph | None = None,
) -> GraphView:
    """Build a level-filtered (``file``, ``module``, ``symbol``) graph view with a node cap."""
    if max_nodes < 1:
        raise ValueError("max_nodes must be >= 1")

    graph = rev_graph or build_revision_graph(store, revision_id)
    files = store.list_files(revision_id)
    symbols = store.list_symbols(revision_id)
    path_to_mod, _file_id_to_mod, _mod_syms = _module_info_from_db(files, symbols)
    mod_to_path = {mod: path for path, mod in path_to_mod.items()}

    raw_nodes: list[GraphViewNode] = []
    raw_edges: list[GraphViewEdge] = []

    if level == "symbol":
        sg = graph.symbol_graph
        for sym_id, data in sg.nodes(data=True):
            raw_nodes.append(
                GraphViewNode(
                    id=str(sym_id),
                    label=str(data["qualified_name"]),
                    level="symbol",
                    path=str(data["file_path"]),
                    module_name=path_to_mod.get(str(data["file_path"])),
                    kind=str(data["kind"].value),
                    start_line=int(data["start_line"]),
                    end_line=int(data["end_line"]),
                    fan_in=int(sg.in_degree(sym_id)),
                    fan_out=int(sg.out_degree(sym_id)),
                )
            )
        for u, v, key, data in sg.edges(keys=True, data=True):
            raw_edges.append(_to_view_edge(key, str(u), str(v), data))

    elif level == "file":
        fg = graph.file_graph
        for path, data in fg.nodes(data=True):
            raw_nodes.append(
                GraphViewNode(
                    id=path,
                    label=path,
                    level="file",
                    path=path,
                    module_name=path_to_mod.get(path),
                    kind=data.get("language"),
                    fan_in=int(fg.in_degree(path)),
                    fan_out=int(fg.out_degree(path)),
                )
            )
        for u_path, v_path, key, data in fg.edges(keys=True, data=True):
            raw_edges.append(_to_view_edge(key, u_path, v_path, data))

    else:  # level == "module"
        mg: nx.MultiDiGraph[str] = nx.MultiDiGraph()
        for mod, path in sorted(mod_to_path.items()):
            mg.add_node(mod, path=path)
        for u_path, v_path, key, data in graph.file_graph.edges(keys=True, data=True):
            u_mod = path_to_mod.get(u_path)
            v_mod = path_to_mod.get(v_path)
            if u_mod and v_mod and u_mod != v_mod:
                mg.add_edge(u_mod, v_mod, key=key, **data)

        for mod, data in mg.nodes(data=True):
            raw_nodes.append(
                GraphViewNode(
                    id=mod,
                    label=mod,
                    level="module",
                    path=str(data["path"]),
                    module_name=mod,
                    kind="module",
                    fan_in=int(mg.in_degree(mod)),
                    fan_out=int(mg.out_degree(mod)),
                )
            )
        for u_mod, v_mod, key, data in mg.edges(keys=True, data=True):
            raw_edges.append(_to_view_edge(key, u_mod, v_mod, data))

    total_nodes = len(raw_nodes)
    total_edges = len(raw_edges)
    truncated = total_nodes > max_nodes

    # Rank nodes by total degree descending, then deterministically by label and id.
    ranked_nodes = sorted(
        raw_nodes,
        key=lambda n: (-(n.fan_in + n.fan_out), n.label, n.id),
    )
    kept_nodes = ranked_nodes[:max_nodes]
    kept_ids = {n.id for n in kept_nodes}
    kept_edges = [e for e in raw_edges if e.source in kept_ids and e.target in kept_ids]
    kept_edges.sort(key=lambda e: e.id)

    return GraphView(
        revision_id=revision_id,
        level=level,
        node_cap=max_nodes,
        total_nodes=total_nodes,
        total_edges=total_edges,
        truncated=truncated,
        nodes=tuple(sorted(kept_nodes, key=lambda n: (n.label, n.id))),
        edges=tuple(kept_edges),
    )


def _to_view_edge(key: int, source: str, target: str, data: dict[str, Any]) -> GraphViewEdge:
    return GraphViewEdge(
        id=int(data.get("edge_id", key)),
        source=source,
        target=target,
        edge_type=data["edge_type"],
        origin=data["origin"],
        resolution_method=data.get("resolution_method"),
        confidence=float(data["confidence"]),
        evidence_path=data.get("evidence_path"),
        evidence_start=data.get("evidence_start"),
        evidence_end=data.get("evidence_end"),
    )

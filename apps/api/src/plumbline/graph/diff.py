"""Deterministic architectural diff between two indexed revisions (step 45).

Computes without any LLM:
  - Added and removed modules
  - Added and removed edges grouped by EdgeType
  - Newly introduced and resolved import cycles
  - Fan-in, fan-out, and instability shifts per module
  - Added and removed detected entry points
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from plumbline.db.store import Store
from plumbline.graph.builder import build_revision_graph
from plumbline.graph.health import (
    EntryPoint,
    ImportCycle,
    build_revision_overview,
    compute_architecture_health,
)


@dataclass(frozen=True, slots=True)
class EdgeDiffItem:
    """A single structural/historical edge added or removed between two revisions."""

    source: str
    target: str
    edge_type: str
    origin: str | None = None


@dataclass(frozen=True, slots=True)
class EdgeTypeDelta:
    """Net added/removed edge counts for a single ``EdgeType``."""

    edge_type: str
    added: int
    removed: int
    net: int


@dataclass(frozen=True, slots=True)
class CouplingShift:
    """Change in fan-in, fan-out, or instability for a module present in both revisions."""

    module_name: str
    path: str
    base_fan_in: int
    head_fan_in: int
    delta_fan_in: int
    base_fan_out: int
    head_fan_out: int
    delta_fan_out: int
    base_instability: float
    head_instability: float
    delta_instability: float


@dataclass(frozen=True, slots=True)
class RevisionDiff:
    """Complete deterministic architectural diff between two indexed revisions."""

    base_revision_id: int
    head_revision_id: int
    base_commit_sha: str
    head_commit_sha: str
    added_modules: tuple[str, ...]
    removed_modules: tuple[str, ...]
    added_edges: tuple[EdgeDiffItem, ...]
    removed_edges: tuple[EdgeDiffItem, ...]
    edge_deltas_by_type: tuple[EdgeTypeDelta, ...]
    new_cycles: tuple[ImportCycle, ...]
    resolved_cycles: tuple[ImportCycle, ...]
    coupling_shifts: tuple[CouplingShift, ...]
    added_entry_points: tuple[EntryPoint, ...]
    removed_entry_points: tuple[EntryPoint, ...]


def _collect_symbol_edge_set(store: Store, revision_id: int) -> dict[tuple[str, str, str], str]:
    rev_graph = build_revision_graph(store, revision_id)
    sg = rev_graph.symbol_graph
    out: dict[tuple[str, str, str], str] = {}
    for u, v, data in sg.edges(data=True):
        src_q = str(sg.nodes[u].get("qualified_name", u))
        dst_q = str(sg.nodes[v].get("qualified_name", v))
        etype = data.get("edge_type")
        etype_str = etype.value if etype is not None else "UNKNOWN"
        origin = data.get("origin")
        origin_str = origin.value if origin is not None else "unknown"
        out[(src_q, dst_q, etype_str)] = origin_str
    return out


def compute_revision_diff(
    store: Store,
    base_revision_id: int,
    head_revision_id: int,
) -> RevisionDiff:
    """Compute a deterministic architectural diff between ``base_revision_id`` and ``head``."""
    base_rev = store.get_revision(base_revision_id)
    head_rev = store.get_revision(head_revision_id)

    base_overview = build_revision_overview(store, base_revision_id)
    head_overview = build_revision_overview(store, head_revision_id)

    base_health = compute_architecture_health(store, base_revision_id)
    head_health = compute_architecture_health(store, head_revision_id)

    # 1. Modules added / removed
    base_mods = {m.module_name for m in base_overview.modules}
    head_mods = {m.module_name for m in head_overview.modules}
    added_modules = tuple(sorted(head_mods - base_mods))
    removed_modules = tuple(sorted(base_mods - head_mods))

    # 2. Edges added / removed and deltas by type
    base_edges = _collect_symbol_edge_set(store, base_revision_id)
    head_edges = _collect_symbol_edge_set(store, head_revision_id)

    added_keys = sorted(set(head_edges) - set(base_edges))
    removed_keys = sorted(set(base_edges) - set(head_edges))

    added_edges = tuple(
        EdgeDiffItem(source=s, target=t, edge_type=et, origin=head_edges[(s, t, et)])
        for s, t, et in added_keys
    )
    removed_edges = tuple(
        EdgeDiffItem(source=s, target=t, edge_type=et, origin=base_edges[(s, t, et)])
        for s, t, et in removed_keys
    )

    added_by_type: dict[str, int] = defaultdict(int)
    removed_by_type: dict[str, int] = defaultdict(int)
    for item in added_edges:
        added_by_type[item.edge_type] += 1
    for item in removed_edges:
        removed_by_type[item.edge_type] += 1

    all_types = sorted(set(added_by_type) | set(removed_by_type))
    edge_deltas_by_type = tuple(
        EdgeTypeDelta(
            edge_type=et,
            added=added_by_type[et],
            removed=removed_by_type[et],
            net=added_by_type[et] - removed_by_type[et],
        )
        for et in all_types
    )

    # 3. Cycles introduced / resolved (keyed by sorted member set)
    base_cycles = {tuple(sorted(c.members)): c for c in base_health.cycles}
    head_cycles = {tuple(sorted(c.members)): c for c in head_health.cycles}
    new_cycles = tuple(head_cycles[k] for k in sorted(set(head_cycles) - set(base_cycles)))
    resolved_cycles = tuple(base_cycles[k] for k in sorted(set(base_cycles) - set(head_cycles)))

    # 4. Fan-in / fan-out / instability shifts for shared modules
    base_coupling = {m.module_name: m for m in base_health.modules}
    head_coupling = {m.module_name: m for m in head_health.modules}
    shifts: list[CouplingShift] = []
    for mod_name in sorted(set(base_coupling) & set(head_coupling)):
        bm = base_coupling[mod_name]
        hm = head_coupling[mod_name]
        d_in = hm.fan_in - bm.fan_in
        d_out = hm.fan_out - bm.fan_out
        d_inst = round(hm.instability - bm.instability, 4)
        if d_in != 0 or d_out != 0 or d_inst != 0.0:
            shifts.append(
                CouplingShift(
                    module_name=mod_name,
                    path=hm.path,
                    base_fan_in=bm.fan_in,
                    head_fan_in=hm.fan_in,
                    delta_fan_in=d_in,
                    base_fan_out=bm.fan_out,
                    head_fan_out=hm.fan_out,
                    delta_fan_out=d_out,
                    base_instability=round(bm.instability, 4),
                    head_instability=round(hm.instability, 4),
                    delta_instability=d_inst,
                )
            )
    shifts.sort(
        key=lambda s: (
            -abs(s.delta_instability),
            -(abs(s.delta_fan_in) + abs(s.delta_fan_out)),
            s.module_name,
        )
    )

    # 5. Changed entry points
    base_eps = {(ep.kind, ep.qualified_name, ep.path): ep for ep in base_health.entry_points}
    head_eps = {(ep.kind, ep.qualified_name, ep.path): ep for ep in head_health.entry_points}
    added_entry_points = tuple(head_eps[k] for k in sorted(set(head_eps) - set(base_eps)))
    removed_entry_points = tuple(base_eps[k] for k in sorted(set(base_eps) - set(head_eps)))

    return RevisionDiff(
        base_revision_id=base_rev.id,
        head_revision_id=head_rev.id,
        base_commit_sha=base_rev.commit_sha,
        head_commit_sha=head_rev.commit_sha,
        added_modules=added_modules,
        removed_modules=removed_modules,
        added_edges=added_edges,
        removed_edges=removed_edges,
        edge_deltas_by_type=edge_deltas_by_type,
        new_cycles=new_cycles,
        resolved_cycles=resolved_cycles,
        coupling_shifts=tuple(shifts),
        added_entry_points=added_entry_points,
        removed_entry_points=removed_entry_points,
    )

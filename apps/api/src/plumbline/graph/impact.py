"""Tiered reverse-dependency impact analysis (spec §9, step 35).

Computes blast radius for a target symbol or file across five strictly separate tiers:
  1. ``direct_reference``     — resolved ``CALLS`` / ``ROUTES_TO`` edges (shows resolution_method)
  2. ``import_dependency``    — ``IMPORTS`` edges to the symbol or its containing module
  3. ``type_relation``        — ``EXTENDS`` type hierarchy edges
  4. ``heuristic_reference``  — textual ``REFERENCES`` or ``origin=heuristic`` edges (flagged)
  5. ``historical_co_change`` — ``CO_CHANGES_WITH`` edges from git history (correlation only)

Tiers are never merged, and historical co-change edges are queried from the separate history
graph and emitted exclusively in ``historical_co_change``.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from plumbline.db.models import EdgeOrigin, EdgeType, ResolutionMethod, SymbolKind
from plumbline.db.store import NotFoundError, Store
from plumbline.graph.builder import RevisionGraph, build_history_graph, build_revision_graph

MAX_IMPACT_DEPTH = 6


class ImpactTier(StrEnum):
    """Five strictly separated impact tiers from Spec Section 9."""

    DIRECT_REFERENCE = "direct_reference"
    IMPORT_DEPENDENCY = "import_dependency"
    TYPE_RELATION = "type_relation"
    HEURISTIC_REFERENCE = "heuristic_reference"
    HISTORICAL_CO_CHANGE = "historical_co_change"


_TIER_META: dict[ImpactTier, tuple[str, str]] = {
    ImpactTier.DIRECT_REFERENCE: (
        "Direct reference",
        "CALLS / ROUTES_TO edges resolved by the parser or resolver.",
    ),
    ImpactTier.IMPORT_DEPENDENCY: (
        "Import dependency",
        "IMPORTS edges targeting the symbol or its containing module.",
    ),
    ImpactTier.TYPE_RELATION: (
        "Type relation",
        "EXTENDS inheritance / type hierarchy edges.",
    ),
    ImpactTier.HEURISTIC_REFERENCE: (
        "Heuristic reference",
        "Textual REFERENCES or heuristic edges (low confidence; verify manually).",
    ),
    ImpactTier.HISTORICAL_CO_CHANGE: (
        "Historical co-change",
        "CO_CHANGES_WITH git-history correlation only (not a structural dependency).",
    ),
}


@dataclass(frozen=True, slots=True)
class ImpactItem:
    """One impacted symbol/file entry within a single impact tier."""

    tier: ImpactTier
    depth: int
    path: str
    symbol: str
    symbol_id: int
    edge_type: EdgeType
    origin: EdgeOrigin
    resolution_method: ResolutionMethod | None
    confidence: float
    via_symbol: str
    evidence_path: str | None = None
    evidence_start: int | None = None
    evidence_end: int | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class ImpactTierBucket:
    """Container for all impacted entries belonging to one tier."""

    tier: ImpactTier
    label: str
    description: str
    items: tuple[ImpactItem, ...]


@dataclass(frozen=True, slots=True)
class ImpactReport:
    """Complete tiered impact analysis report for one target in a pinned revision."""

    revision_id: int
    commit_sha: str
    target_type: Literal["symbol", "file"]
    target: str
    target_symbol_ids: tuple[int, ...]
    target_paths: tuple[str, ...]
    max_depth: int
    cycles_encountered: bool
    tiers: dict[ImpactTier, ImpactTierBucket]

    def tier_counts(self) -> dict[str, int]:
        return {tier.value: len(bucket.items) for tier, bucket in self.tiers.items()}


def _classify_structural_edge(
    edge_type: EdgeType,
    origin: EdgeOrigin,
) -> ImpactTier | None:
    """Map a structural edge to its single impact tier, or ``None`` if non-impacting."""
    if edge_type is EdgeType.CO_CHANGES_WITH or origin is EdgeOrigin.HISTORY:
        return None
    if edge_type is EdgeType.DEFINES:
        return None
    if origin is EdgeOrigin.HEURISTIC or edge_type is EdgeType.REFERENCES:
        return ImpactTier.HEURISTIC_REFERENCE
    if edge_type is EdgeType.EXTENDS:
        return ImpactTier.TYPE_RELATION
    if edge_type is EdgeType.IMPORTS:
        return ImpactTier.IMPORT_DEPENDENCY
    return ImpactTier.DIRECT_REFERENCE


def _note_for_tier(tier: ImpactTier) -> str | None:
    if tier is ImpactTier.HEURISTIC_REFERENCE:
        return "heuristic textual match (low confidence)"
    if tier is ImpactTier.HISTORICAL_CO_CHANGE:
        return "correlation only (not a structural dependency)"
    return None


def analyze_impact(
    store: Store,
    revision_id: int,
    *,
    symbol_id: int | None = None,
    qualified_name: str | None = None,
    file_path: str | None = None,
    max_depth: int = 2,
    structural_graph: RevisionGraph | None = None,
    history_graph: RevisionGraph | None = None,
) -> ImpactReport:
    """Run tiered reverse-dependency impact analysis for a symbol or file.

    Raises:
        ValueError: if ``max_depth`` is out of range or no target selector is provided.
        NotFoundError: if ``revision_id`` or the requested target does not exist.
    """
    if max_depth < 1 or max_depth > MAX_IMPACT_DEPTH:
        raise ValueError(f"max_depth must be between 1 and {MAX_IMPACT_DEPTH}, got {max_depth}")
    if symbol_id is None and qualified_name is None and file_path is None:
        raise ValueError("Provide at least one of symbol_id, qualified_name, or file_path.")

    rev = store.get_revision(revision_id)
    s_graph = (
        structural_graph
        if structural_graph is not None
        else build_revision_graph(store, revision_id)
    )
    h_graph = (
        history_graph if history_graph is not None else build_history_graph(store, revision_id)
    )

    sg = s_graph.symbol_graph
    seed_ids: list[int] = []
    target_type: Literal["symbol", "file"]
    target_label: str

    if symbol_id is not None:
        if symbol_id not in sg:
            raise NotFoundError(f"Symbol id {symbol_id} not found in revision {revision_id}.")
        seed_ids = [symbol_id]
        target_type = "symbol"
        target_label = str(sg.nodes[symbol_id].get("qualified_name", symbol_id))
    elif qualified_name is not None:
        matched = s_graph.symbol_ids_for(qualified_name)
        if not matched:
            raise NotFoundError(f"Symbol {qualified_name!r} not found in revision {revision_id}.")
        seed_ids = list(matched)
        target_type = "symbol"
        target_label = qualified_name
    else:
        assert file_path is not None  # noqa: S101
        if file_path not in s_graph.file_graph:
            raise NotFoundError(f"File {file_path!r} not found in revision {revision_id}.")
        seed_ids = sorted(
            nid for nid, data in sg.nodes(data=True) if data.get("file_path") == file_path
        )
        target_type = "file"
        target_label = file_path

    seed_set = set(seed_ids)
    target_paths = tuple(
        sorted(
            {
                str(sg.nodes[nid]["file_path"])
                for nid in seed_ids
                if sg.nodes[nid].get("file_path") is not None
            }
            | ({file_path} if file_path is not None else set())
        )
    )

    # Identify containing module symbol IDs for symbol targets so IMPORTS edges targeting
    # the containing module are captured in Tier 2 (Spec §9).
    containing_module_ids: set[int] = set()
    if target_type == "symbol":
        target_path_set = set(target_paths)
        for nid, data in sg.nodes(data=True):
            if (
                data.get("kind") is SymbolKind.MODULE
                and data.get("file_path") in target_path_set
                and nid not in seed_set
            ):
                containing_module_ids.add(nid)

    # Per-tier deduplication: (symbol_id, edge_type, origin, resolution_method) -> best ImpactItem
    tier_maps: dict[
        ImpactTier, dict[tuple[int, EdgeType, EdgeOrigin, ResolutionMethod | None], ImpactItem]
    ] = {tier: {} for tier in ImpactTier}

    def _record(item: ImpactItem) -> None:
        key = (item.symbol_id, item.edge_type, item.origin, item.resolution_method)
        existing = tier_maps[item.tier].get(key)
        if existing is None or (
            item.depth < existing.depth
            or (item.depth == existing.depth and item.confidence > existing.confidence)
        ):
            tier_maps[item.tier][key] = item

    # 1. Reverse BFS over structural edges (cycle-safe)
    cycles_encountered = False
    visited_depth: dict[int, int] = {nid: 0 for nid in seed_ids}
    queue: deque[tuple[int, int, bool]] = deque()
    for nid in seed_ids:
        queue.append((nid, 0, False))
    for mod_id in sorted(containing_module_ids):
        # Containing module is only expanded for IMPORTS edges at depth 1 (Spec §9).
        queue.append((mod_id, 0, True))

    while queue:
        cur_id, cur_depth, imports_only = queue.popleft()
        if cur_depth >= max_depth:
            continue
        cur_qname = str(sg.nodes[cur_id].get("qualified_name", cur_id))

        for src_id, _dst_id, data in sg.in_edges(cur_id, data=True):
            edge_type = data.get("edge_type")
            origin = data.get("origin")
            if not isinstance(edge_type, EdgeType) or not isinstance(origin, EdgeOrigin):
                continue

            tier = _classify_structural_edge(edge_type, origin)
            if tier is None:
                continue
            if imports_only and tier is not ImpactTier.IMPORT_DEPENDENCY:
                continue

            if src_id in seed_set:
                cycles_encountered = True
                continue

            next_depth = cur_depth + 1
            src_node = sg.nodes[src_id]
            res_method = data.get("resolution_method")
            item = ImpactItem(
                tier=tier,
                depth=next_depth,
                path=str(src_node.get("file_path", "")),
                symbol=str(src_node.get("qualified_name", src_id)),
                symbol_id=src_id,
                edge_type=edge_type,
                origin=origin,
                resolution_method=res_method if isinstance(res_method, ResolutionMethod) else None,
                confidence=float(data.get("confidence", 0.0)),
                via_symbol=cur_qname,
                evidence_path=data.get("evidence_path"),
                evidence_start=data.get("evidence_start"),
                evidence_end=data.get("evidence_end"),
                note=_note_for_tier(tier),
            )
            _record(item)

            # Propagate only non-heuristic structural tiers; detect cycles when revisiting nodes.
            if tier is ImpactTier.HEURISTIC_REFERENCE:
                continue
            prev_depth = visited_depth.get(src_id)
            if prev_depth is not None:
                if prev_depth <= cur_depth:
                    cycles_encountered = True
                continue
            visited_depth[src_id] = next_depth
            if next_depth < max_depth:
                queue.append((src_id, next_depth, False))

    # 2. Historical co-change tier from the separate history graph (never mixed with structural)
    hg_sym = h_graph.symbol_graph
    target_path_set = set(target_paths)
    history_seed_ids = {
        nid for nid, data in hg_sym.nodes(data=True) if data.get("file_path") in target_path_set
    }
    for h_seed in sorted(history_seed_ids):
        seed_qname = str(hg_sym.nodes[h_seed].get("qualified_name", h_seed))
        # Co-change edges are stored symmetrically (A->B and B->A); inspect outgoing from seed
        # so confidence reflects support / commits(target_file).
        for _u, dst_id, data in hg_sym.out_edges(h_seed, data=True):
            edge_type = data.get("edge_type")
            origin = data.get("origin")
            if edge_type is not EdgeType.CO_CHANGES_WITH or origin is not EdgeOrigin.HISTORY:
                continue
            dst_node = hg_sym.nodes[dst_id]
            dst_path = str(dst_node.get("file_path", ""))
            if dst_path in target_path_set:
                continue
            _record(
                ImpactItem(
                    tier=ImpactTier.HISTORICAL_CO_CHANGE,
                    depth=1,
                    path=dst_path,
                    symbol=str(dst_node.get("qualified_name", dst_id)),
                    symbol_id=dst_id,
                    edge_type=EdgeType.CO_CHANGES_WITH,
                    origin=EdgeOrigin.HISTORY,
                    resolution_method=None,
                    confidence=float(data.get("confidence", 0.0)),
                    via_symbol=seed_qname,
                    evidence_path=data.get("evidence_path"),
                    evidence_start=data.get("evidence_start"),
                    evidence_end=data.get("evidence_end"),
                    note=_note_for_tier(ImpactTier.HISTORICAL_CO_CHANGE),
                )
            )

    tiers: dict[ImpactTier, ImpactTierBucket] = {}
    for tier in ImpactTier:
        label, desc = _TIER_META[tier]
        ordered = tuple(
            sorted(
                tier_maps[tier].values(),
                key=lambda it: (it.depth, -it.confidence, it.path, it.symbol),
            )
        )
        tiers[tier] = ImpactTierBucket(tier=tier, label=label, description=desc, items=ordered)

    return ImpactReport(
        revision_id=revision_id,
        commit_sha=rev.commit_sha,
        target_type=target_type,
        target=target_label,
        target_symbol_ids=tuple(seed_ids),
        target_paths=target_paths,
        max_depth=max_depth,
        cycles_encountered=cycles_encountered,
        tiers=tiers,
    )

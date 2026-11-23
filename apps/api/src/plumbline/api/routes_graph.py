"""Graph, overview, and architecture health API routes (prompt step 17)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from plumbline.api.errors import APIError, ErrorCode
from plumbline.db.models import (
    EdgeOrigin,
    EdgeType,
    ParserCoverage,
    ParseStatus,
    ResolutionMethod,
    RevisionStatus,
)
from plumbline.db.store import NotFoundError, Store
from plumbline.graph.health import (
    EntryPoint,
    EntryPointKind,
    GraphLevel,
    build_graph_view,
    build_revision_overview,
    compute_architecture_health,
)


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class EntryPointResponse(_Schema):
    kind: EntryPointKind
    module_name: str
    path: str
    symbol_id: int | None
    qualified_name: str
    start_line: int
    end_line: int
    reason: str


class ModuleSummaryResponse(_Schema):
    module_name: str
    path: str
    package: str
    language: str | None
    parse_status: ParseStatus | None
    symbol_count: int
    class_count: int
    function_count: int
    method_count: int
    imports: list[str]
    imported_by: list[str]
    docstring: str | None


class RevisionOverviewResponse(_Schema):
    revision_id: int
    repository_id: int
    commit_sha: str
    status: RevisionStatus
    parser_coverage: ParserCoverage | None
    file_count: int
    symbol_count: int
    edge_count: int
    languages: dict[str, int]
    edge_counts_by_type: dict[str, int]
    modules: list[ModuleSummaryResponse]
    entry_points: list[EntryPointResponse]


class GraphNodeResponse(_Schema):
    id: str
    label: str
    level: GraphLevel
    path: str | None = None
    module_name: str | None = None
    kind: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    fan_in: int
    fan_out: int


class GraphEdgeResponse(_Schema):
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


class RevisionGraphResponse(_Schema):
    revision_id: int
    commit_sha: str
    level: GraphLevel
    node_cap: int
    total_nodes: int
    total_edges: int
    truncated: bool
    nodes: list[GraphNodeResponse]
    edges: list[GraphEdgeResponse]


class ImportCycleResponse(_Schema):
    members: list[str]
    shortest_cycle: list[str]


class ModuleCouplingResponse(_Schema):
    module_name: str
    path: str
    package: str
    fan_in: int
    fan_out: int
    instability: float


class PackageCouplingResponse(_Schema):
    package: str
    module_count: int
    fan_in: int
    fan_out: int
    instability: float


class StabilityViolationResponse(_Schema):
    source_module: str
    target_module: str
    source_instability: float
    target_instability: float


class RevisionHealthResponse(_Schema):
    revision_id: int
    commit_sha: str
    module_count: int
    cycle_count: int
    cycles: list[ImportCycleResponse]
    modules: list[ModuleCouplingResponse]
    packages: list[PackageCouplingResponse]
    stability_violations: list[StabilityViolationResponse]
    entry_points: list[EntryPointResponse]


def _entry_point_response(ep: EntryPoint) -> EntryPointResponse:
    return EntryPointResponse(
        kind=ep.kind,
        module_name=ep.module_name,
        path=ep.path,
        symbol_id=ep.symbol_id,
        qualified_name=ep.qualified_name,
        start_line=ep.start_line,
        end_line=ep.end_line,
        reason=ep.reason,
    )


def build_graph_router(store: Store) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["graph"])

    @router.get("/revisions/{revision_id}/overview", response_model=RevisionOverviewResponse)
    def get_revision_overview(revision_id: int) -> RevisionOverviewResponse:
        try:
            rev = store.get_revision(revision_id)
        except NotFoundError as exc:
            raise APIError(404, ErrorCode.NOT_FOUND, f"Revision {revision_id} not found.") from exc

        overview = build_revision_overview(store, revision_id)
        return RevisionOverviewResponse(
            revision_id=rev.id,
            repository_id=rev.repository_id,
            commit_sha=rev.commit_sha,
            status=rev.status,
            parser_coverage=rev.parser_coverage,
            file_count=overview.file_count,
            symbol_count=overview.symbol_count,
            edge_count=overview.edge_count,
            languages=overview.languages,
            edge_counts_by_type=overview.edge_counts_by_type,
            modules=[
                ModuleSummaryResponse(
                    module_name=m.module_name,
                    path=m.path,
                    package=m.package,
                    language=m.language,
                    parse_status=m.parse_status,
                    symbol_count=m.symbol_count,
                    class_count=m.class_count,
                    function_count=m.function_count,
                    method_count=m.method_count,
                    imports=list(m.imports),
                    imported_by=list(m.imported_by),
                    docstring=m.docstring,
                )
                for m in overview.modules
            ],
            entry_points=[_entry_point_response(ep) for ep in overview.entry_points],
        )

    @router.get("/revisions/{revision_id}/graph", response_model=RevisionGraphResponse)
    def get_revision_graph(
        revision_id: int,
        level: Annotated[GraphLevel, Query()] = "module",
        max_nodes: Annotated[int, Query(ge=1, le=2000)] = 200,
    ) -> RevisionGraphResponse:
        try:
            rev = store.get_revision(revision_id)
        except NotFoundError as exc:
            raise APIError(404, ErrorCode.NOT_FOUND, f"Revision {revision_id} not found.") from exc

        view = build_graph_view(store, revision_id, level=level, max_nodes=max_nodes)
        return RevisionGraphResponse(
            revision_id=rev.id,
            commit_sha=rev.commit_sha,
            level=view.level,
            node_cap=view.node_cap,
            total_nodes=view.total_nodes,
            total_edges=view.total_edges,
            truncated=view.truncated,
            nodes=[
                GraphNodeResponse(
                    id=n.id,
                    label=n.label,
                    level=n.level,
                    path=n.path,
                    module_name=n.module_name,
                    kind=n.kind,
                    start_line=n.start_line,
                    end_line=n.end_line,
                    fan_in=n.fan_in,
                    fan_out=n.fan_out,
                )
                for n in view.nodes
            ],
            edges=[
                GraphEdgeResponse(
                    id=e.id,
                    source=e.source,
                    target=e.target,
                    edge_type=e.edge_type,
                    origin=e.origin,
                    resolution_method=e.resolution_method,
                    confidence=e.confidence,
                    evidence_path=e.evidence_path,
                    evidence_start=e.evidence_start,
                    evidence_end=e.evidence_end,
                )
                for e in view.edges
            ],
        )

    @router.get("/revisions/{revision_id}/health", response_model=RevisionHealthResponse)
    def get_revision_health(revision_id: int) -> RevisionHealthResponse:
        try:
            rev = store.get_revision(revision_id)
        except NotFoundError as exc:
            raise APIError(404, ErrorCode.NOT_FOUND, f"Revision {revision_id} not found.") from exc

        health = compute_architecture_health(store, revision_id)
        return RevisionHealthResponse(
            revision_id=rev.id,
            commit_sha=rev.commit_sha,
            module_count=health.module_count,
            cycle_count=len(health.cycles),
            cycles=[
                ImportCycleResponse(
                    members=list(c.members),
                    shortest_cycle=list(c.shortest_cycle),
                )
                for c in health.cycles
            ],
            modules=[
                ModuleCouplingResponse(
                    module_name=m.module_name,
                    path=m.path,
                    package=m.package,
                    fan_in=m.fan_in,
                    fan_out=m.fan_out,
                    instability=m.instability,
                )
                for m in health.modules
            ],
            packages=[
                PackageCouplingResponse(
                    package=p.package,
                    module_count=p.module_count,
                    fan_in=p.fan_in,
                    fan_out=p.fan_out,
                    instability=p.instability,
                )
                for p in health.packages
            ],
            stability_violations=[
                StabilityViolationResponse(
                    source_module=v.source_module,
                    target_module=v.target_module,
                    source_instability=v.source_instability,
                    target_instability=v.target_instability,
                )
                for v in health.stability_violations
            ],
            entry_points=[_entry_point_response(ep) for ep in health.entry_points],
        )

    return router

"""GET /api/diff endpoint for deterministic architectural revision diffs (step 45)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from plumbline.api.errors import APIError, ErrorCode
from plumbline.api.routes_graph import EntryPointResponse, ImportCycleResponse
from plumbline.db.store import NotFoundError, Store
from plumbline.graph.diff import compute_revision_diff


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class EdgeDiffItemResponse(_Schema):
    source: str
    target: str
    edge_type: str
    origin: str | None = None


class EdgeTypeDeltaResponse(_Schema):
    edge_type: str
    added: int
    removed: int
    net: int


class CouplingShiftResponse(_Schema):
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


class RevisionDiffResponse(_Schema):
    base_revision_id: int
    head_revision_id: int
    base_commit_sha: str
    head_commit_sha: str
    added_modules: list[str]
    removed_modules: list[str]
    added_edge_count: int
    removed_edge_count: int
    added_edges: list[EdgeDiffItemResponse]
    removed_edges: list[EdgeDiffItemResponse]
    edge_deltas_by_type: list[EdgeTypeDeltaResponse]
    new_cycles: list[ImportCycleResponse]
    resolved_cycles: list[ImportCycleResponse]
    coupling_shifts: list[CouplingShiftResponse]
    added_entry_points: list[EntryPointResponse]
    removed_entry_points: list[EntryPointResponse]


def build_diff_router(store: Store) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["diff"])

    @router.get("/diff", response_model=RevisionDiffResponse)
    def get_revision_diff(
        base: Annotated[int, Query(ge=1, description="Base indexed revision ID")],
        head: Annotated[int, Query(ge=1, description="Head indexed revision ID")],
    ) -> RevisionDiffResponse:
        try:
            diff = compute_revision_diff(store, base, head)
        except NotFoundError as exc:
            raise APIError(404, ErrorCode.NOT_FOUND, str(exc)) from exc

        return RevisionDiffResponse(
            base_revision_id=diff.base_revision_id,
            head_revision_id=diff.head_revision_id,
            base_commit_sha=diff.base_commit_sha,
            head_commit_sha=diff.head_commit_sha,
            added_modules=list(diff.added_modules),
            removed_modules=list(diff.removed_modules),
            added_edge_count=len(diff.added_edges),
            removed_edge_count=len(diff.removed_edges),
            added_edges=[
                EdgeDiffItemResponse(
                    source=e.source,
                    target=e.target,
                    edge_type=e.edge_type,
                    origin=e.origin,
                )
                for e in diff.added_edges
            ],
            removed_edges=[
                EdgeDiffItemResponse(
                    source=e.source,
                    target=e.target,
                    edge_type=e.edge_type,
                    origin=e.origin,
                )
                for e in diff.removed_edges
            ],
            edge_deltas_by_type=[
                EdgeTypeDeltaResponse(
                    edge_type=d.edge_type,
                    added=d.added,
                    removed=d.removed,
                    net=d.net,
                )
                for d in diff.edge_deltas_by_type
            ],
            new_cycles=[
                ImportCycleResponse(
                    members=list(c.members),
                    shortest_cycle=list(c.shortest_cycle),
                )
                for c in diff.new_cycles
            ],
            resolved_cycles=[
                ImportCycleResponse(
                    members=list(c.members),
                    shortest_cycle=list(c.shortest_cycle),
                )
                for c in diff.resolved_cycles
            ],
            coupling_shifts=[
                CouplingShiftResponse(
                    module_name=s.module_name,
                    path=s.path,
                    base_fan_in=s.base_fan_in,
                    head_fan_in=s.head_fan_in,
                    delta_fan_in=s.delta_fan_in,
                    base_fan_out=s.base_fan_out,
                    head_fan_out=s.head_fan_out,
                    delta_fan_out=s.delta_fan_out,
                    base_instability=s.base_instability,
                    head_instability=s.head_instability,
                    delta_instability=s.delta_instability,
                )
                for s in diff.coupling_shifts
            ],
            added_entry_points=[
                EntryPointResponse(
                    kind=ep.kind,
                    module_name=ep.module_name,
                    path=ep.path,
                    symbol_id=ep.symbol_id,
                    qualified_name=ep.qualified_name,
                    start_line=ep.start_line,
                    end_line=ep.end_line,
                    reason=ep.reason,
                )
                for ep in diff.added_entry_points
            ],
            removed_entry_points=[
                EntryPointResponse(
                    kind=ep.kind,
                    module_name=ep.module_name,
                    path=ep.path,
                    symbol_id=ep.symbol_id,
                    qualified_name=ep.qualified_name,
                    start_line=ep.start_line,
                    end_line=ep.end_line,
                    reason=ep.reason,
                )
                for ep in diff.removed_entry_points
            ],
        )

    return router

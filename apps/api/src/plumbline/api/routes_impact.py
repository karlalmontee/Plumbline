"""POST /api/revisions/{id}/impact endpoint for tiered impact analysis (step 35)."""

from __future__ import annotations

from typing import Literal, Self

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, model_validator

from plumbline.api.errors import APIError, ErrorCode
from plumbline.db.models import EdgeOrigin, EdgeType, ResolutionMethod
from plumbline.db.store import NotFoundError, Store
from plumbline.graph.impact import (
    MAX_IMPACT_DEPTH,
    ImpactItem,
    ImpactTier,
    ImpactTierBucket,
    analyze_impact,
)


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ImpactRequest(_Schema):
    symbol: str | None = Field(default=None, min_length=1)
    symbol_id: int | None = Field(default=None, ge=1)
    path: str | None = Field(default=None, min_length=1)
    depth: int = Field(default=2, ge=1, le=MAX_IMPACT_DEPTH)

    @model_validator(mode="after")
    def _check_target_provided(self) -> Self:
        if self.symbol is None and self.symbol_id is None and self.path is None:
            raise ValueError("Provide at least one of 'symbol', 'symbol_id', or 'path'.")
        return self


class ImpactItemResponse(_Schema):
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
    evidence_path: str | None
    evidence_start: int | None
    evidence_end: int | None
    note: str | None


class ImpactTierBucketResponse(_Schema):
    tier: ImpactTier
    label: str
    description: str
    items: list[ImpactItemResponse]


class ImpactResponse(_Schema):
    revision_id: int
    commit_sha: str
    target_type: Literal["symbol", "file"]
    target: str
    target_symbol_ids: list[int]
    target_paths: list[str]
    max_depth: int
    cycles_encountered: bool
    tier_counts: dict[str, int]
    direct_reference: ImpactTierBucketResponse
    import_dependency: ImpactTierBucketResponse
    type_relation: ImpactTierBucketResponse
    heuristic_reference: ImpactTierBucketResponse
    historical_co_change: ImpactTierBucketResponse


def _item_to_response(item: ImpactItem) -> ImpactItemResponse:
    return ImpactItemResponse(
        tier=item.tier,
        depth=item.depth,
        path=item.path,
        symbol=item.symbol,
        symbol_id=item.symbol_id,
        edge_type=item.edge_type,
        origin=item.origin,
        resolution_method=item.resolution_method,
        confidence=item.confidence,
        via_symbol=item.via_symbol,
        evidence_path=item.evidence_path,
        evidence_start=item.evidence_start,
        evidence_end=item.evidence_end,
        note=item.note,
    )


def _bucket_to_response(bucket: ImpactTierBucket) -> ImpactTierBucketResponse:
    return ImpactTierBucketResponse(
        tier=bucket.tier,
        label=bucket.label,
        description=bucket.description,
        items=[_item_to_response(it) for it in bucket.items],
    )


def build_impact_router(store: Store) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["impact"])

    @router.post("/revisions/{revision_id}/impact", response_model=ImpactResponse)
    def impact_revision(revision_id: int, req: ImpactRequest) -> ImpactResponse:
        try:
            report = analyze_impact(
                store,
                revision_id,
                symbol_id=req.symbol_id,
                qualified_name=req.symbol,
                file_path=req.path,
                max_depth=req.depth,
            )
        except NotFoundError as exc:
            raise APIError(404, ErrorCode.NOT_FOUND, str(exc)) from exc
        except ValueError as exc:
            raise APIError(422, ErrorCode.VALIDATION_ERROR, str(exc)) from exc

        return ImpactResponse(
            revision_id=report.revision_id,
            commit_sha=report.commit_sha,
            target_type=report.target_type,
            target=report.target,
            target_symbol_ids=list(report.target_symbol_ids),
            target_paths=list(report.target_paths),
            max_depth=report.max_depth,
            cycles_encountered=report.cycles_encountered,
            tier_counts=report.tier_counts(),
            direct_reference=_bucket_to_response(report.tiers[ImpactTier.DIRECT_REFERENCE]),
            import_dependency=_bucket_to_response(report.tiers[ImpactTier.IMPORT_DEPENDENCY]),
            type_relation=_bucket_to_response(report.tiers[ImpactTier.TYPE_RELATION]),
            heuristic_reference=_bucket_to_response(report.tiers[ImpactTier.HEURISTIC_REFERENCE]),
            historical_co_change=_bucket_to_response(report.tiers[ImpactTier.HISTORICAL_CO_CHANGE]),
        )

    return router

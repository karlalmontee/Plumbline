"""Ingestion API routes: repository registration, idempotent indexing, and job polling (step 09)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from plumbline.api.errors import APIError, ErrorCode
from plumbline.db.models import JobStatus, RepositoryIn, RevisionStatus
from plumbline.db.store import NotFoundError, Store
from plumbline.ingest.fetcher import FetchError, FetchFailure
from plumbline.ingest.pipeline import IndexingService
from plumbline.security.url_validator import URLValidationError, validate_repo_url


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RegisterRepositoryRequest(_Schema):
    url: str = Field(min_length=1)


class RepositoryResponse(_Schema):
    id: int
    provider: str
    canonical_url: str
    display_name: str
    created_at: datetime


class StartIndexRequest(_Schema):
    ref: str | None = None


class StartIndexResponse(_Schema):
    job_id: int
    revision_id: int
    commit_sha: str
    status: JobStatus
    stage: str
    reused: bool


class SkippedFileResponse(_Schema):
    path: str
    reason: str
    size_bytes: int
    language: str | None


class ScanSummaryResponse(_Schema):
    allowed_count: int
    skipped_count: int
    total_bytes: int
    languages: dict[str, int]
    skip_counts: dict[str, int]


class JobStatusResponse(_Schema):
    job_id: int
    revision_id: int
    repository_id: int
    commit_sha: str
    revision_status: RevisionStatus
    stage: str
    progress: float
    status: JobStatus
    warnings: list[str]
    error: str | None
    scan_summary: ScanSummaryResponse
    skipped_files: list[SkippedFileResponse]
    created_at: datetime
    updated_at: datetime


def build_ingest_router(store: Store, indexer: IndexingService) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["ingest"])

    @router.post("/repositories", response_model=RepositoryResponse, status_code=201)
    def register_repository(
        body: RegisterRepositoryRequest, response: Response
    ) -> RepositoryResponse:
        try:
            canonical = validate_repo_url(body.url)
        except URLValidationError as exc:
            raise APIError(
                400, ErrorCode.BAD_REQUEST, f"{exc.reason.value}: {exc.message}"
            ) from exc

        existing = store.find_repository_by_url(canonical.url)
        if existing is not None:
            response.status_code = 200
            repo = existing
        else:
            repo = store.add_repository(
                RepositoryIn(
                    provider="github",
                    canonical_url=canonical.url,
                    display_name=canonical.display_name,
                )
            )
        return RepositoryResponse(
            id=repo.id,
            provider=repo.provider,
            canonical_url=repo.canonical_url,
            display_name=repo.display_name,
            created_at=repo.created_at,
        )

    @router.post(
        "/repositories/{repository_id}/index",
        response_model=StartIndexResponse,
        status_code=202,
    )
    def start_index(
        repository_id: int,
        response: Response,
        body: StartIndexRequest | None = None,
    ) -> StartIndexResponse:
        ref = None if body is None else body.ref
        try:
            result = indexer.start_index(repository_id, ref=ref)
        except NotFoundError as exc:
            raise APIError(
                404, ErrorCode.NOT_FOUND, f"Repository {repository_id} not found."
            ) from exc
        except URLValidationError as exc:
            raise APIError(
                400, ErrorCode.BAD_REQUEST, f"{exc.reason.value}: {exc.message}"
            ) from exc
        except FetchError as exc:
            if exc.reason is FetchFailure.REF_NOT_FOUND:
                raise APIError(404, ErrorCode.NOT_FOUND, exc.message) from exc
            if exc.reason in (FetchFailure.INVALID_REF, FetchFailure.INVALID_REMOTE):
                raise APIError(400, ErrorCode.BAD_REQUEST, exc.message) from exc
            raise APIError(502, ErrorCode.BAD_REQUEST, exc.message) from exc

        if result.reused:
            response.status_code = 200
        return StartIndexResponse(
            job_id=result.job.id,
            revision_id=result.revision.id,
            commit_sha=result.revision.commit_sha,
            status=result.job.status,
            stage=result.job.stage,
            reused=result.reused,
        )

    @router.get("/jobs/{job_id}", response_model=JobStatusResponse)
    def get_job(job_id: int) -> JobStatusResponse:
        try:
            job = store.get_job(job_id)
            revision = store.get_revision(job.revision_id)
        except NotFoundError as exc:
            raise APIError(404, ErrorCode.NOT_FOUND, f"Job {job_id} not found.") from exc

        files = store.list_files(revision.id)
        allowed_count = 0
        total_bytes = 0
        languages: Counter[str] = Counter()
        skip_counts: Counter[str] = Counter()
        skipped_files: list[SkippedFileResponse] = []

        for f in files:
            if f.skip_reason is None:
                allowed_count += 1
                total_bytes += f.size_bytes
                languages[f.language or "unknown"] += 1
            else:
                skip_counts[f.skip_reason] += 1
                skipped_files.append(
                    SkippedFileResponse(
                        path=f.path,
                        reason=f.skip_reason,
                        size_bytes=f.size_bytes,
                        language=f.language,
                    )
                )

        return JobStatusResponse(
            job_id=job.id,
            revision_id=revision.id,
            repository_id=revision.repository_id,
            commit_sha=revision.commit_sha,
            revision_status=revision.status,
            stage=job.stage,
            progress=job.progress,
            status=job.status,
            warnings=job.warnings,
            error=job.error,
            scan_summary=ScanSummaryResponse(
                allowed_count=allowed_count,
                skipped_count=len(skipped_files),
                total_bytes=total_bytes,
                languages=dict(sorted(languages.items())),
                skip_counts=dict(sorted(skip_counts.items())),
            ),
            skipped_files=skipped_files,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )

    return router

"""Background indexing pipeline and idempotent job orchestration (prompt step 09).

Stages (M1):
  queued (0.0) -> fetch (0.15) -> scan (0.45) -> persist_scan (0.70)
               -> parse [stub] (0.85) -> graph [stub] (0.95) -> done (1.0)

The revision is marked ``ready`` ONLY after allowed files, skipped files and warnings have been
persisted to SQLite.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path

from plumbline.db.models import (
    FileIn,
    Job,
    JobIn,
    JobStatus,
    Repository,
    Revision,
    RevisionIn,
    RevisionStatus,
)
from plumbline.db.store import Store
from plumbline.ingest.fetcher import (
    FetchLimits,
    Snapshot,
    fetch_snapshot,
    resolve_remote_ref,
    validate_ref,
)
from plumbline.ingest.persist import (
    collect_revision_edges,
    persist_parsed_revision,
)
from plumbline.ingest.scanner import ScanLimits, ScanReport, scan_snapshot
from plumbline.parser import (
    JavaScriptTreeSitterParser,
    ParseResult,
    ParserRegistry,
    PythonTreeSitterParser,
    TypeScriptTreeSitterParser,
    parse_snapshot,
)
from plumbline.resolver import ResolvedEdge
from plumbline.security.secrets import redact
from plumbline.security.url_validator import (
    CanonicalRepoURL,
    ensure_public_resolution,
    validate_repo_url,
)

logger = logging.getLogger(__name__)

PARSER_VERSION = "0.1.0-m1"

RefResolverFn = Callable[[Repository, str, FetchLimits], str]
SnapshotFetcherFn = Callable[[Repository, str, FetchLimits], AbstractContextManager[Snapshot]]
ParsedTransformFn = Callable[
    [list[ParseResult], list[ResolvedEdge]],
    tuple[list[ParseResult], list[ResolvedEdge]],
]


@dataclass(frozen=True, slots=True)
class IndexConfig:
    scan_limits: ScanLimits = field(default_factory=ScanLimits)
    fetch_limits: FetchLimits = field(default_factory=FetchLimits)
    parser_version: str = PARSER_VERSION

    @property
    def config_hash(self) -> str:
        payload = {
            "parser_version": self.parser_version,
            "max_files": self.scan_limits.max_files,
            "max_file_bytes": self.scan_limits.max_file_bytes,
            "max_total_bytes": self.scan_limits.max_total_bytes,
            "max_repo_bytes": self.fetch_limits.max_bytes,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class StartIndexResult:
    revision: Revision
    job: Job
    reused: bool


def _default_ref_resolver(repo: Repository, ref: str, limits: FetchLimits) -> str:
    canonical = validate_repo_url(repo.canonical_url)
    ensure_public_resolution(canonical.host)
    return resolve_remote_ref(canonical.url, ref, allowed_protocol="https", limits=limits)


def _default_snapshot_fetcher(
    repo: Repository, commit_sha: str, limits: FetchLimits
) -> AbstractContextManager[Snapshot]:
    canonical = CanonicalRepoURL(
        host=validate_repo_url(repo.canonical_url).host,
        owner=repo.display_name.split("/", 1)[0],
        repo=repo.display_name.split("/", 1)[1],
    )
    return fetch_snapshot(canonical, commit_sha, limits=limits)


def _scan_report_to_file_rows(revision_id: int, report: ScanReport) -> list[FileIn]:
    rows: list[FileIn] = [
        FileIn(
            revision_id=revision_id,
            path=f.path,
            language=f.language,
            size_bytes=f.size_bytes,
            content_hash=f.content_hash,
            parse_status=None,
            skip_reason=None,
        )
        for f in report.allowed
    ]
    rows.extend(
        FileIn(
            revision_id=revision_id,
            path=s.path,
            language=s.language,
            size_bytes=s.size_bytes,
            content_hash=None,
            parse_status=None,
            skip_reason=s.reason.value,
        )
        for s in report.skipped
    )
    return rows


class IndexingService:
    """Owns the single-worker background queue and executes indexing jobs."""

    def __init__(
        self,
        store: Store,
        *,
        config: IndexConfig | None = None,
        resolve_ref: RefResolverFn | None = None,
        fetch_repo: SnapshotFetcherFn | None = None,
        parser_registry: ParserRegistry | None = None,
        transform_parsed: ParsedTransformFn | None = None,
    ) -> None:
        self.store = store
        self.config = config or IndexConfig()
        self._resolve_ref = resolve_ref or _default_ref_resolver
        self._fetch_repo = fetch_repo or _default_snapshot_fetcher
        self._parser_registry = parser_registry or ParserRegistry(
            [
                PythonTreeSitterParser(),
                TypeScriptTreeSitterParser(),
                JavaScriptTreeSitterParser(),
            ]
        )
        self._transform_parsed = transform_parsed
        # Single worker enforces SQLite's single-writer rule and bounds concurrent clones.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plumbline-index")

    def shutdown(self, *, wait: bool = True) -> None:
        self._executor.shutdown(wait=wait)

    def start_index(self, repository_id: int, ref: str | None = None) -> StartIndexResult:
        """Start (or reuse) an indexing job for ``(repository_id, commit_sha, config_hash)``."""
        repo = self.store.get_repository(repository_id)
        wanted_ref = "HEAD" if ref is None else validate_ref(ref)
        commit_sha = self._resolve_ref(repo, wanted_ref, self.config.fetch_limits)
        cfg_hash = self.config.config_hash

        existing = self.store.find_revision_or_none(repo.id, commit_sha, cfg_hash)
        if existing is not None and existing.status is not RevisionStatus.FAILED:
            existing_job = self.store.find_latest_job(existing.id)
            if existing_job is not None:
                return StartIndexResult(revision=existing, job=existing_job, reused=True)

        if existing is None:
            revision = self.store.add_revision(
                RevisionIn(
                    repository_id=repo.id,
                    commit_sha=commit_sha,
                    branch_label=wanted_ref if wanted_ref != commit_sha else None,
                    parser_version=self.config.parser_version,
                    config_hash=cfg_hash,
                    status=RevisionStatus.PENDING,
                )
            )
        else:
            revision = self.store.set_revision_status(existing.id, RevisionStatus.PENDING)

        job = self.store.add_job(
            JobIn(
                revision_id=revision.id,
                stage="queued",
                progress=0.0,
                status=JobStatus.QUEUED,
            )
        )
        self._submit(repo, revision, job)
        return StartIndexResult(revision=revision, job=job, reused=False)

    def _submit(self, repo: Repository, revision: Revision, job: Job) -> Future[None]:
        return self._executor.submit(self._run_job, repo, revision, job)

    def _run_job(self, repo: Repository, revision: Revision, job: Job) -> None:
        try:
            self.store.set_revision_status(revision.id, RevisionStatus.INDEXING)
            self.store.update_job(job.id, stage="fetch", progress=0.15, status=JobStatus.RUNNING)

            with self._fetch_repo(repo, revision.commit_sha, self.config.fetch_limits) as snap:
                self.store.update_job(job.id, stage="scan", progress=0.45)
                report = scan_snapshot(snap.path, self.config.scan_limits)

                self.store.update_job(
                    job.id,
                    stage="persist_scan",
                    progress=0.70,
                    warnings=list(report.warnings),
                )
                file_rows = _scan_report_to_file_rows(revision.id, report)
                self.store.save_files_atomic(revision.id, file_rows)

                self._stage_parse(snap.path, revision.id, job.id, report)
                self._stage_graph_stub(revision.id, job.id)

            # Mark revision ready ONLY after scan summary, skipped files, warnings and
            # parser coverage are stored.
            self.store.set_revision_status(revision.id, RevisionStatus.READY)
            self.store.update_job(job.id, stage="done", progress=1.0, status=JobStatus.SUCCEEDED)
        except Exception as exc:
            safe_error = redact(f"{type(exc).__name__}: {exc}")
            logger.error("index job_id=%s failed: %s", job.id, safe_error)
            self.store.set_revision_status(revision.id, RevisionStatus.FAILED)
            self.store.update_job(job.id, status=JobStatus.FAILED, error=safe_error)

    def _stage_parse(
        self, snapshot_root: Path, revision_id: int, job_id: int, report: ScanReport
    ) -> None:
        self.store.update_job(job_id, stage="parse", progress=0.85)
        results, coverage = parse_snapshot(snapshot_root, report.allowed, self._parser_registry)
        edges = collect_revision_edges(results, snapshot_root=snapshot_root)
        if self._transform_parsed is not None:
            results, edges = self._transform_parsed(results, edges)
        statuses = {res.path: res.parse_status for res in results}
        self.store.update_file_parse_statuses(revision_id, statuses)
        self.store.set_revision_parser_coverage(revision_id, coverage)
        persist_parsed_revision(
            self.store,
            revision_id,
            snapshot_root,
            report.allowed,
            results,
            edges,
        )

    def _stage_graph_stub(self, _revision_id: int, job_id: int) -> None:
        self.store.update_job(job_id, stage="graph", progress=0.95)

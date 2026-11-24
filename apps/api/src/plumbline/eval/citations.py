"""Deterministic citation validity checker for revision, path, and line span (step 21)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from plumbline.db.models import SymbolKind
from plumbline.db.store import Store


class CitationCheckFailure(StrEnum):
    """Machine-readable reason a citation failed deterministic validation."""

    STALE_REVISION = "stale_revision"
    MISSING_PATH = "missing_path"
    INVALID_SPAN = "invalid_span"
    SPAN_OUT_OF_BOUNDS = "span_out_of_bounds"


@dataclass(frozen=True, slots=True)
class CitationCandidate:
    """A citation emitted by a model or benchmark to be checked against an indexed revision."""

    revision: str
    path: str
    start_line: int
    end_line: int
    symbol: str | None = None


@dataclass(frozen=True, slots=True)
class CitationCheckResult:
    """Result of validating one citation against a pinned revision's indexed file set."""

    citation: CitationCandidate
    valid: bool
    failures: tuple[CitationCheckFailure, ...]
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class CitationBatchReport:
    """Aggregate citation validity summary across a batch of citations."""

    total: int
    valid_count: int
    invalid_count: int
    validity_rate: float
    results: tuple[CitationCheckResult, ...]


@dataclass(frozen=True, slots=True)
class IndexedFileIndex:
    """Pinned commit SHA and line counts for every indexed (non-skipped) file in a revision."""

    commit_sha: str
    file_line_counts: Mapping[str, int]

    @classmethod
    def from_store(
        cls,
        store: Store,
        revision_id: int,
        *,
        snapshot_root: Path | None = None,
    ) -> IndexedFileIndex:
        """Build an ``IndexedFileIndex`` from SQLite records for ``revision_id``."""
        rev = store.get_revision(revision_id)
        files = [f for f in store.list_files(revision_id) if f.skip_reason is None]
        files_by_id = {f.id: f.path for f in files}

        line_counts: dict[str, int] = {}
        for sym in store.list_symbols(revision_id):
            if sym.kind is SymbolKind.MODULE:
                path = files_by_id.get(sym.file_id)
                if path is not None:
                    line_counts[path] = max(line_counts.get(path, 0), sym.end_line)

        for chunk in store.list_chunks(revision_id):
            path = files_by_id.get(chunk.file_id)
            if path is not None:
                line_counts[path] = max(line_counts.get(path, 0), chunk.end_line)

        for f in files:
            if f.path in line_counts:
                continue
            if snapshot_root is not None:
                disk_path = snapshot_root / f.path
                if disk_path.is_file():
                    raw = disk_path.read_bytes()
                    line_counts[f.path] = max(1, len(raw.splitlines()))
                    continue
            line_counts[f.path] = 1

        return cls(commit_sha=rev.commit_sha, file_line_counts=line_counts)


def check_citation(
    citation: CitationCandidate,
    index: IndexedFileIndex,
) -> CitationCheckResult:
    """Validate that a citation matches the pinned revision, an indexed path, and a valid span."""
    failures: list[CitationCheckFailure] = []
    reasons: list[str] = []

    if citation.revision != index.commit_sha:
        failures.append(CitationCheckFailure.STALE_REVISION)
        reasons.append(
            f"citation revision {citation.revision!r} does not match pinned {index.commit_sha!r}"
        )

    span_well_formed = citation.start_line >= 1 and citation.end_line >= citation.start_line
    if not span_well_formed:
        failures.append(CitationCheckFailure.INVALID_SPAN)
        reasons.append(
            f"invalid line span {citation.start_line}..{citation.end_line} "
            "(requires 1 <= start_line <= end_line)"
        )

    max_line = index.file_line_counts.get(citation.path)
    if max_line is None:
        failures.append(CitationCheckFailure.MISSING_PATH)
        reasons.append(f"path {citation.path!r} is not in the indexed file set")
    elif span_well_formed and citation.end_line > max_line:
        failures.append(CitationCheckFailure.SPAN_OUT_OF_BOUNDS)
        reasons.append(
            f"end_line {citation.end_line} exceeds file length {max_line} for {citation.path!r}"
        )

    valid = len(failures) == 0
    return CitationCheckResult(
        citation=citation,
        valid=valid,
        failures=tuple(failures),
        reason=None if valid else "; ".join(reasons),
    )


def check_citations(
    citations: Sequence[CitationCandidate],
    index: IndexedFileIndex,
) -> CitationBatchReport:
    """Validate a batch of citations and compute the validity rate."""
    results = tuple(check_citation(c, index) for c in citations)
    total = len(results)
    valid_count = sum(1 for r in results if r.valid)
    invalid_count = total - valid_count
    rate = 1.0 if total == 0 else valid_count / total
    return CitationBatchReport(
        total=total,
        valid_count=valid_count,
        invalid_count=invalid_count,
        validity_rate=rate,
        results=results,
    )

"""Ingestion: fetch, scan and index untrusted repositories."""

from plumbline.ingest.fetcher import (
    FetchError,
    FetchFailure,
    FetchLimits,
    Snapshot,
    fetch_from,
    fetch_snapshot,
    resolve_remote_ref,
    validate_ref,
)
from plumbline.ingest.persist import (
    ConsistencyError,
    collect_revision_edges,
    persist_parsed_revision,
    validate_edge_endpoints,
    validate_symbol_spans,
)
from plumbline.ingest.pipeline import IndexConfig, IndexingService, StartIndexResult
from plumbline.ingest.scanner import (
    EXCLUDED_DIR_NAMES,
    ScanLimits,
    ScannedFile,
    ScanReport,
    SkippedFile,
    SkipReason,
    detect_language,
    scan_snapshot,
)

__all__ = [
    "EXCLUDED_DIR_NAMES",
    "ConsistencyError",
    "FetchError",
    "FetchFailure",
    "FetchLimits",
    "IndexConfig",
    "IndexingService",
    "ScanLimits",
    "ScanReport",
    "ScannedFile",
    "SkipReason",
    "SkippedFile",
    "Snapshot",
    "StartIndexResult",
    "collect_revision_edges",
    "detect_language",
    "fetch_from",
    "fetch_snapshot",
    "persist_parsed_revision",
    "resolve_remote_ref",
    "scan_snapshot",
    "validate_edge_endpoints",
    "validate_ref",
    "validate_symbol_spans",
]

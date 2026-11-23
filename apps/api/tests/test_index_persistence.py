"""End-to-end tests for persisting symbols, edges, chunks, and consistency checks (step 15)."""

from __future__ import annotations

import subprocess
import time
from contextlib import AbstractContextManager
from dataclasses import replace
from pathlib import Path

import pytest

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    EdgeOrigin,
    EdgeType,
    JobStatus,
    Repository,
    RepositoryIn,
    ResolutionMethod,
    RevisionStatus,
)
from plumbline.db.store import Store
from plumbline.ingest import (
    ConsistencyError,
    FetchLimits,
    IndexConfig,
    IndexingService,
    ScanLimits,
    Snapshot,
    fetch_from,
    resolve_remote_ref,
    validate_edge_endpoints,
    validate_symbol_spans,
)
from plumbline.ingest.pipeline import ParsedTransformFn
from plumbline.parser import ParsedSymbol, ParseResult, PythonTreeSitterParser
from plumbline.resolver import ResolvedEdge

PY_BASIC_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_basic"

GIT_IDENTITY = [
    "-c",
    "user.name=Fixture",
    "-c",
    "user.email=fixture@example.invalid",
    "-c",
    "commit.gpgsign=false",
]


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(  # noqa: S603
        ["git", *GIT_IDENTITY, *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _create_git_fixture(tmp_path: Path, source_root: Path) -> tuple[Path, str]:
    repo_dir = tmp_path / "origin"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "uploadpack.allowAnySHA1InWant", "true")

    for file_path in sorted(source_root.rglob("*")):
        if file_path.is_file():
            rel = file_path.relative_to(source_root)
            dest = repo_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(file_path.read_bytes())

    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-q", "-m", "fixture snapshot")
    sha = _git(repo_dir, "rev-parse", "HEAD")
    return repo_dir, sha


def _run_index_job(
    tmp_path: Path,
    repo_dir: Path,
    *,
    transform_parsed: ParsedTransformFn | None = None,
) -> tuple[Store, int, int]:
    work_root = tmp_path / "work"
    work_root.mkdir(exist_ok=True)
    remote_uri = repo_dir.as_uri()

    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/py-basic", display_name="owner/basic")
    )

    def local_resolve(_repo: Repository, ref: str, limits: FetchLimits) -> str:
        return resolve_remote_ref(
            remote_uri, ref, allowed_protocol="file", limits=limits, work_root=work_root
        )

    def local_fetch(
        _repo: Repository, commit_sha: str, limits: FetchLimits
    ) -> AbstractContextManager[Snapshot]:
        return fetch_from(
            remote_uri,
            commit_sha,
            allowed_protocol="file",
            limits=limits,
            work_root=work_root,
        )

    indexer = IndexingService(
        store,
        config=IndexConfig(
            scan_limits=ScanLimits(max_files=50),
            fetch_limits=FetchLimits(timeout_seconds=60, max_bytes=50 * 1024 * 1024),
        ),
        resolve_ref=local_resolve,
        fetch_repo=local_fetch,
        transform_parsed=transform_parsed,
    )
    try:
        started = indexer.start_index(repo.id, ref="main")
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            job = store.get_job(started.job.id)
            if job.status in (JobStatus.SUCCEEDED, JobStatus.FAILED):
                break
            time.sleep(0.05)
        else:
            raise AssertionError("index job timed out")
        return store, started.revision.id, started.job.id
    finally:
        indexer.shutdown()


def test_pipeline_end_to_end_on_py_basic_persists_symbols_edges_and_chunks(
    tmp_path: Path,
) -> None:
    repo_dir, _ = _create_git_fixture(tmp_path, PY_BASIC_ROOT)
    store, rev_id, job_id = _run_index_job(tmp_path, repo_dir)

    job = store.get_job(job_id)
    assert job.status is JobStatus.SUCCEEDED
    assert job.error is None

    rev = store.get_revision(rev_id)
    assert rev.status is RevisionStatus.READY
    assert rev.parser_coverage is not None
    assert rev.parser_coverage.ok.files == 3

    symbols = store.list_symbols(rev_id)
    by_qname = {s.qualified_name: s for s in symbols}
    assert "pkg.service.AuthService" in by_qname
    assert "pkg.service.AuthService.login" in by_qname
    assert "pkg.service.AuthService.refresh" in by_qname
    assert "pkg.utils.add" in by_qname
    assert "pkg.utils.outer.inner" in by_qname

    # Every symbol span in SQLite maps back to the real defining lines in py_basic.
    files_by_id = {f.id: f for f in store.list_files(rev_id)}
    for sym in symbols:
        f_row = files_by_id[sym.file_id]
        lines = (PY_BASIC_ROOT / f_row.path).read_text(encoding="utf-8").splitlines()
        assert 1 <= sym.start_line <= sym.end_line <= max(1, len(lines))
        if sym.kind.value != "module":
            span_text = "\n".join(lines[sym.start_line - 1 : sym.end_line])
            assert sym.name in span_text

    edges = store.list_edges(rev_id)
    assert len(edges) > 0
    edge_types = {e.edge_type for e in edges}
    assert EdgeType.DEFINES in edge_types
    assert EdgeType.CALLS in edge_types

    # Every edge endpoint exists in stored symbols.
    symbol_ids = {s.id for s in symbols}
    for edge in edges:
        assert edge.source_id in symbol_ids
        assert edge.target_id in symbol_ids

    # Chunks are written for both symbol-aligned Python files and fallback README.md.
    chunks = store.list_chunks(rev_id)
    assert len(chunks) >= len([s for s in symbols if s.kind.value != "module"]) + 1
    assert any(c.symbol_id is not None for c in chunks)
    assert any(c.symbol_id is None and "README.md" in c.header for c in chunks)


def test_deliberately_corrupted_symbol_span_fails_index_job(tmp_path: Path) -> None:
    repo_dir, _ = _create_git_fixture(tmp_path, PY_BASIC_ROOT)

    def corrupt_symbol_span(
        results: list[ParseResult], edges: list[ResolvedEdge]
    ) -> tuple[list[ParseResult], list[ResolvedEdge]]:
        first = results[0]
        bad_sym: ParsedSymbol = replace(first.symbols[-1], start_line=999, end_line=1005)
        corrupted = replace(first, symbols=(*first.symbols[:-1], bad_sym))
        return [corrupted, *results[1:]], edges

    store, rev_id, job_id = _run_index_job(tmp_path, repo_dir, transform_parsed=corrupt_symbol_span)

    job = store.get_job(job_id)
    assert job.status is JobStatus.FAILED
    assert job.error is not None
    assert "ConsistencyError" in job.error
    assert "exceeds file line count" in job.error

    rev = store.get_revision(rev_id)
    assert rev.status is RevisionStatus.FAILED


def test_deliberately_corrupted_edge_endpoint_fails_index_job(tmp_path: Path) -> None:
    repo_dir, _ = _create_git_fixture(tmp_path, PY_BASIC_ROOT)

    def corrupt_edge_endpoint(
        results: list[ParseResult], edges: list[ResolvedEdge]
    ) -> tuple[list[ParseResult], list[ResolvedEdge]]:
        dangling = ResolvedEdge(
            source_symbol=results[0].module_name,
            target_symbol="pkg.nonexistent.ghost_function",
            edge_type=EdgeType.CALLS,
            origin=EdgeOrigin.RESOLVER,
            resolution_method=ResolutionMethod.LOCAL_SCOPE,
            confidence=0.95,
            evidence_path=results[0].path,
            evidence_start=1,
            evidence_end=1,
        )
        return results, [*edges, dangling]

    store, rev_id, job_id = _run_index_job(
        tmp_path, repo_dir, transform_parsed=corrupt_edge_endpoint
    )

    job = store.get_job(job_id)
    assert job.status is JobStatus.FAILED
    assert job.error is not None
    assert "ConsistencyError" in job.error
    assert "pkg.nonexistent.ghost_function" in job.error

    rev = store.get_revision(rev_id)
    assert rev.status is RevisionStatus.FAILED


def test_direct_consistency_validators_reject_mismatched_text_and_endpoints() -> None:
    parser = PythonTreeSitterParser()
    raw = (PY_BASIC_ROOT / "pkg" / "utils.py").read_bytes()
    res = parser.parse("pkg/utils.py", raw)

    # Corrupt symbol name so it does not appear in its own span.
    wrong_name_sym = replace(res.symbols[1], name="wrong_identifier_name")
    bad_res = replace(res, symbols=(res.symbols[0], wrong_name_sym, *res.symbols[2:]))
    with pytest.raises(ConsistencyError, match="does not contain"):
        validate_symbol_spans(PY_BASIC_ROOT, [bad_res])

    # Corrupt edge source endpoint.
    bad_edge = ResolvedEdge(
        source_symbol="missing.caller",
        target_symbol=res.symbols[1].qualified_name,
        edge_type=EdgeType.CALLS,
        origin=EdgeOrigin.RESOLVER,
        resolution_method=ResolutionMethod.LOCAL_SCOPE,
        confidence=0.95,
        evidence_path=res.path,
        evidence_start=1,
        evidence_end=1,
    )
    with pytest.raises(ConsistencyError, match="source endpoint"):
        validate_edge_endpoints([res], [bad_edge])

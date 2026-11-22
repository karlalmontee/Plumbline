"""Tests for syntax-error tolerance and parser coverage reporting (step 12)."""

from __future__ import annotations

import subprocess
import time
from contextlib import AbstractContextManager
from pathlib import Path

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    FileIn,
    ParseStatus,
    Repository,
    RepositoryIn,
    RevisionIn,
    RevisionStatus,
)
from plumbline.db.store import Store
from plumbline.ingest.fetcher import FetchLimits, Snapshot, fetch_from, resolve_remote_ref
from plumbline.ingest.pipeline import IndexConfig, IndexingService
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import (
    ParseResult,
    ParserRegistry,
    PythonTreeSitterParser,
    compute_coverage,
    parse_file_safe,
    parse_snapshot,
)

FIXTURE_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_broken"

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


def test_valid_and_empty_files_parse_ok() -> None:
    parser = PythonTreeSitterParser()

    valid_bytes = (FIXTURE_ROOT / "valid.py").read_bytes()
    valid_res = parser.parse("valid.py", valid_bytes)
    assert valid_res.parse_status is ParseStatus.OK
    assert valid_res.has_errors is False
    assert valid_res.error_count == 0
    assert valid_res.line_count == len(valid_bytes.splitlines())
    assert [s.qualified_name for s in valid_res.symbols] == ["valid", "valid.healthy"]

    empty_bytes = (FIXTURE_ROOT / "empty.py").read_bytes()
    empty_res = parser.parse("empty.py", empty_bytes)
    assert empty_res.parse_status is ParseStatus.OK
    assert empty_res.has_errors is False
    assert empty_res.line_count == len(empty_bytes.splitlines())
    assert [s.qualified_name for s in empty_res.symbols] == ["empty"]

    zero_res = parser.parse("zero.py", b"")
    assert zero_res.parse_status is ParseStatus.OK
    assert zero_res.line_count == 0
    assert [s.qualified_name for s in zero_res.symbols] == ["zero"]


def test_partial_file_keeps_valid_symbols_and_drops_broken_header() -> None:
    parser = PythonTreeSitterParser()
    raw = (FIXTURE_ROOT / "partial_bad_func.py").read_bytes()
    res = parser.parse("partial_bad_func.py", raw)

    assert res.parse_status is ParseStatus.PARTIAL
    assert res.has_errors is True
    assert res.error_count >= 1
    assert res.line_count == len(raw.splitlines())

    qnames = [s.qualified_name for s in res.symbols]
    assert "partial_bad_func" in qnames
    assert "partial_bad_func.before_error" in qnames
    assert "partial_bad_func.RecoveredService" in qnames
    assert "partial_bad_func.RecoveredService.run" in qnames
    assert "partial_bad_func.after_error" in qnames
    assert "partial_bad_func.broken_header" not in qnames

    lines = raw.decode("utf-8").splitlines()
    for sym in res.symbols:
        assert 1 <= sym.start_line <= sym.end_line <= len(lines)
        if sym.name != "partial_bad_func":
            assert sym.name in lines[sym.start_line - 1]


def test_partial_unclosed_string_preserves_preceding_code() -> None:
    parser = PythonTreeSitterParser()
    raw = (FIXTURE_ROOT / "partial_unclosed_string.py").read_bytes()
    res = parser.parse("partial_unclosed_string.py", raw)

    assert res.parse_status is ParseStatus.PARTIAL
    assert res.has_errors is True
    assert [s.qualified_name for s in res.symbols] == [
        "partial_unclosed_string",
        "partial_unclosed_string.good_before_unclosed",
    ]
    assert len(res.imports) == 1
    assert res.imports[0].module == "os"


def test_totally_broken_file_returns_failed_without_raising() -> None:
    parser = PythonTreeSitterParser()
    raw = (FIXTURE_ROOT / "totally_broken.py").read_bytes()
    res = parser.parse("totally_broken.py", raw)

    assert res.parse_status is ParseStatus.FAILED
    assert res.has_errors is True
    assert res.error_count >= 1
    assert res.line_count == 2
    assert res.symbols == ()
    assert res.imports == ()


def test_invalid_utf8_and_truncated_input_never_raise() -> None:
    parser = PythonTreeSitterParser()

    bad_utf8 = b"def ok_fn():\n    return 1\n\xff\xfe\xfd\n"
    res = parser.parse("bad_utf8.py", bad_utf8)
    assert res.parse_status in (ParseStatus.PARTIAL, ParseStatus.FAILED)
    assert res.has_errors is True

    truncated = b"def incomplete(a, b"
    res2 = parser.parse("truncated.py", truncated)
    assert res2.parse_status is ParseStatus.FAILED
    assert res2.symbols == ()


def test_parse_file_safe_catches_unexpected_adapter_exceptions() -> None:
    class CrashingParser:
        @property
        def language(self) -> str:
            return "python"

        def parse(self, path: str, source: bytes) -> ParseResult:
            raise RuntimeError(f"boom on {path} ({len(source)} bytes)")

    res = parse_file_safe(CrashingParser(), "pkg/boom.py", b"x = 1\ny = 2\n")
    assert res.parse_status is ParseStatus.FAILED
    assert res.has_errors is True
    assert res.line_count == 2
    assert res.error_message is not None
    assert "RuntimeError: boom" in res.error_message


def test_parse_snapshot_and_coverage_summary_on_broken_fixture() -> None:
    scan_report = scan_snapshot(FIXTURE_ROOT, ScanLimits())
    registry = ParserRegistry([PythonTreeSitterParser()])

    results, coverage = parse_snapshot(FIXTURE_ROOT, scan_report.allowed, registry)
    by_path = {r.path: r for r in results}

    assert by_path["valid.py"].parse_status is ParseStatus.OK
    assert by_path["empty.py"].parse_status is ParseStatus.OK
    assert by_path["partial_bad_func.py"].parse_status is ParseStatus.PARTIAL
    assert by_path["partial_unclosed_string.py"].parse_status is ParseStatus.PARTIAL
    assert by_path["totally_broken.py"].parse_status is ParseStatus.FAILED

    assert coverage.ok.files == 2
    assert coverage.partial.files == 2
    assert coverage.failed.files == 1
    assert coverage.unsupported.files == 1  # README.md
    assert coverage.total_files == 6

    expected_ok_lines = by_path["valid.py"].line_count + by_path["empty.py"].line_count
    expected_partial_lines = (
        by_path["partial_bad_func.py"].line_count + by_path["partial_unclosed_string.py"].line_count
    )
    expected_failed_lines = by_path["totally_broken.py"].line_count
    expected_md_lines = len((FIXTURE_ROOT / "README.md").read_bytes().splitlines())

    assert coverage.ok.lines == expected_ok_lines
    assert coverage.partial.lines == expected_partial_lines
    assert coverage.failed.lines == expected_failed_lines
    assert coverage.unsupported.lines == expected_md_lines
    assert coverage.total_lines == (
        expected_ok_lines + expected_partial_lines + expected_failed_lines + expected_md_lines
    )
    assert coverage.by_language == {
        "markdown": {"ok": 0, "partial": 0, "failed": 0, "unsupported": 1},
        "python": {"ok": 2, "partial": 2, "failed": 1, "unsupported": 0},
    }


def test_store_persists_parser_coverage_and_file_statuses() -> None:
    conn = connect(":memory:")
    applied = apply_migrations(conn)
    assert "0002_parser_coverage" in applied
    assert apply_migrations(conn) == []

    store = Store(conn)
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/broken", display_name="owner/broken")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="b" * 40,
            parser_version="0.2.0",
            config_hash="cfg1",
        )
    )
    assert rev.parser_coverage is None

    store.save_files_atomic(
        rev.id,
        [
            FileIn(revision_id=rev.id, path="valid.py", language="python", size_bytes=50),
            FileIn(revision_id=rev.id, path="broken.py", language="python", size_bytes=40),
        ],
    )
    parser = PythonTreeSitterParser()
    r1 = parser.parse("valid.py", b"def a():\n    return 1\n")
    r2 = parser.parse("broken.py", b"{{{ ???\n")
    cov = compute_coverage([r1, r2])

    store.update_file_parse_statuses(rev.id, {r1.path: r1.parse_status, r2.path: r2.parse_status})
    updated_rev = store.set_revision_parser_coverage(rev.id, cov)

    assert updated_rev.parser_coverage == cov
    reloaded = store.get_revision(rev.id)
    assert reloaded.parser_coverage == cov

    files = {f.path: f.parse_status for f in store.list_files(rev.id)}
    assert files == {"valid.py": ParseStatus.OK, "broken.py": ParseStatus.FAILED}


def test_pipeline_stores_parser_coverage_with_broken_files(tmp_path: Path) -> None:
    repo_dir = tmp_path / "broken-origin"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "uploadpack.allowAnySHA1InWant", "true")

    for name in (
        "README.md",
        "valid.py",
        "partial_bad_func.py",
        "partial_unclosed_string.py",
        "totally_broken.py",
        "empty.py",
    ):
        (repo_dir / name).write_bytes((FIXTURE_ROOT / name).read_bytes())

    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-q", "-m", "broken fixture")

    work_root = tmp_path / "work"
    work_root.mkdir()
    remote_uri = repo_dir.as_uri()

    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/broken", display_name="owner/broken")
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
    )
    try:
        started = indexer.start_index(repo.id, ref="main")
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            job = store.get_job(started.job.id)
            if job.status.value in ("succeeded", "failed"):
                break
            time.sleep(0.05)
        else:
            raise AssertionError("index job timed out")

        assert job.status.value == "succeeded"
        assert job.error is None

        rev = store.get_revision(started.revision.id)
        assert rev.status is RevisionStatus.READY
        assert rev.parser_coverage is not None
        assert rev.parser_coverage.ok.files == 2
        assert rev.parser_coverage.partial.files == 2
        assert rev.parser_coverage.failed.files == 1
        assert rev.parser_coverage.unsupported.files == 1
        assert rev.parser_coverage.total_files == 6

        file_statuses = {
            f.path: f.parse_status for f in store.list_files(rev.id) if not f.skip_reason
        }
        assert file_statuses == {
            "README.md": None,
            "empty.py": ParseStatus.OK,
            "partial_bad_func.py": ParseStatus.PARTIAL,
            "partial_unclosed_string.py": ParseStatus.PARTIAL,
            "totally_broken.py": ParseStatus.FAILED,
            "valid.py": ParseStatus.OK,
        }
    finally:
        indexer.shutdown()

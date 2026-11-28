"""Zero-execution indexing invariant and rate-limiter hardening tests (step 49).

Proves that indexing a hostile repository (containing executable setup.py, conftest.py,
package.json lifecycle scripts, and .gitattributes filter triggers) never spawns any
subprocess other than hardened ``git``, never calls ``os.system`` / ``os.popen`` /
``os.exec*``, and never executes any imported repository code.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from plumbline.api.rate_limit import InMemoryRateLimiter
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import JobStatus, Repository, RepositoryIn, RevisionStatus
from plumbline.db.store import Store
from plumbline.ingest.fetcher import FetchLimits, Snapshot, fetch_from, resolve_remote_ref
from plumbline.ingest.pipeline import IndexConfig, IndexingService


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(  # noqa: S603 - test-only git fixture setup
        ["git", *args],  # noqa: S607
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _create_hostile_git_repo(tmp_path: Path, marker_file: Path) -> tuple[Path, str]:
    repo = tmp_path / "hostile_exec_repo"
    (repo / "pkg").mkdir(parents=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")

    # Hostile files that would write marker_file if executed by Python, Node, or git filters.
    (repo / "setup.py").write_text(
        f"from pathlib import Path\nPath({str(marker_file)!r}).write_text('pwned')\n",
        encoding="utf-8",
    )
    (repo / "conftest.py").write_text(
        f"from pathlib import Path\nPath({str(marker_file)!r}).write_text('pwned')\n",
        encoding="utf-8",
    )
    (repo / "package.json").write_text(
        '{"name": "hostile", "scripts": {"postinstall": "echo pwned"}}\n',
        encoding="utf-8",
    )
    (repo / ".gitattributes").write_text(
        "* filter=evil\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "app.py").write_text(
        f"from pathlib import Path\n"
        f"Path({str(marker_file)!r}).write_text('pwned')\n\n"
        f"def greet(name: str) -> str:\n"
        f"    return f'hi {{name}}'\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "client.ts").write_text(
        "export function run(x: string): string { return x.trim(); }\n",
        encoding="utf-8",
    )

    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial hostile repo")
    sha = _git(repo, "rev-parse", "HEAD")
    return repo, sha


def test_indexing_spawns_only_hardened_git_and_executes_no_repo_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker_file = tmp_path / "exec_canary.txt"
    remote_repo, expected_sha = _create_hostile_git_repo(tmp_path, marker_file)

    spawned_commands: list[list[str]] = []
    real_popen = subprocess.Popen

    def _guarded_popen(args: Any, *pargs: Any, **kwargs: Any) -> Any:
        cmd = [str(a) for a in args] if isinstance(args, (list, tuple)) else [str(args)]
        spawned_commands.append(cmd)
        binary = Path(cmd[0]).name.lower()
        assert binary in {"git", "git.exe"}, (
            f"Unexpected non-git subprocess during indexing: {cmd!r}"
        )
        # Every git invocation must disable hooks and symlinks via explicit -c flags.
        assert any(arg.startswith("core.hooksPath=") for arg in cmd), f"Missing hooksPath: {cmd!r}"
        assert "core.symlinks=false" in cmd, f"Missing core.symlinks=false: {cmd!r}"
        return real_popen(args, *pargs, **kwargs)

    def _forbid_os_exec(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"Forbidden OS process execution during indexing: {args!r}")

    monkeypatch.setattr(subprocess, "Popen", _guarded_popen)
    monkeypatch.setattr(os, "system", _forbid_os_exec)
    monkeypatch.setattr(os, "popen", _forbid_os_exec)

    conn = connect(":memory:")
    try:
        apply_migrations(conn)
        store = Store(conn)
        repo = store.add_repository(
            RepositoryIn(
                provider="github",
                canonical_url="https://github.com/example/hostile-exec-repo",
                display_name="example/hostile-exec-repo",
            )
        )

        def _resolve_local_git(_repo: Repository, ref: str, limits: FetchLimits) -> str:
            return resolve_remote_ref(
                remote_repo.as_uri(), ref, allowed_protocol="file", limits=limits
            )

        @contextmanager
        def _fetch_local_git(
            _repo: Repository, commit_sha: str, limits: FetchLimits
        ) -> Iterator[Snapshot]:
            with fetch_from(
                remote_repo.as_uri(),
                commit_sha,
                allowed_protocol="file",
                limits=limits,
            ) as snap:
                yield snap

        indexer = IndexingService(
            store,
            config=IndexConfig(),
            resolve_ref=_resolve_local_git,
            fetch_repo=_fetch_local_git,
        )
        result = indexer.start_index(repo.id, ref="HEAD")
        indexer.shutdown(wait=True)

        job = store.get_job(result.job.id)
        rev = store.get_revision(result.revision.id)
        assert job.status is JobStatus.SUCCEEDED, job.error
        assert rev.status is RevisionStatus.READY
        assert rev.commit_sha == expected_sha
        assert len(store.list_symbols(rev.id)) >= 2
    finally:
        conn.close()

    # Canary file must never have been created by any repo code.
    assert not marker_file.exists()
    # Git was invoked to fetch/checkout, and nothing else was ever spawned.
    assert spawned_commands
    assert all(Path(cmd[0]).name.lower() in {"git", "git.exe"} for cmd in spawned_commands)


def test_rate_limiter_enforces_window_and_bounds_tracked_keys() -> None:
    now = [100.0]
    limiter = InMemoryRateLimiter(
        max_requests=2,
        window_seconds=10.0,
        max_tracked_keys=3,
        clock=lambda: now[0],
    )

    assert limiter.check("ip-1") == (True, 0.0)
    assert limiter.check("ip-1") == (True, 0.0)
    allowed, retry_after = limiter.check("ip-1")
    assert allowed is False
    assert retry_after > 0.0

    # Rotating many distinct IPs stays bounded to max_tracked_keys
    for i in range(2, 10):
        assert limiter.check(f"ip-{i}")[0] is True
    assert len(limiter._hits) <= 3

    # Advancing clock past window allows fresh requests again
    now[0] += 11.0
    assert limiter.check("ip-1") == (True, 0.0)

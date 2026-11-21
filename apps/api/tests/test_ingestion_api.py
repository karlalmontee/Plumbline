"""End-to-end offline tests for the ingestion API and background job pipeline (step 09)."""

from __future__ import annotations

import subprocess
import time
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plumbline.api import create_app
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import Repository
from plumbline.db.store import Store
from plumbline.ingest.fetcher import FetchLimits, Snapshot, fetch_from, resolve_remote_ref
from plumbline.ingest.pipeline import IndexConfig, IndexingService
from plumbline.ingest.scanner import ScanLimits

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


@pytest.fixture
def fixture_repo(tmp_path: Path) -> tuple[Path, str, str]:
    """Create a local git repo with allowed, excluded, binary, and secret files."""
    repo = tmp_path / "fixture-origin"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")

    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("def greet() -> str:\n    return 'hi'\n", encoding="utf-8")
    (repo / "README.md").write_text("# Fixture\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=ghp_" + "A" * 36 + "\n", encoding="utf-8")
    (repo / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "dep.js").write_text("module.exports = 1;\n", encoding="utf-8")

    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial fixture")
    sha = _git(repo, "rev-parse", "HEAD")
    return repo, repo.as_uri(), sha


@pytest.fixture
def client_and_store(
    fixture_repo: tuple[Path, str, str], tmp_path: Path
) -> tuple[TestClient, Store, IndexingService]:
    _, remote_uri, _ = fixture_repo
    work_root = tmp_path / "work"
    work_root.mkdir()

    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)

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
            scan_limits=ScanLimits(
                max_files=100, max_file_bytes=1024 * 1024, max_total_bytes=10 * 1024 * 1024
            ),
            fetch_limits=FetchLimits(timeout_seconds=60, max_bytes=50 * 1024 * 1024),
        ),
        resolve_ref=local_resolve,
        fetch_repo=local_fetch,
    )
    app = create_app(store=store, indexing_service=indexer)
    return TestClient(app), store, indexer


def _poll_until_done(client: TestClient, job_id: int, timeout: float = 15.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        data: dict[str, object] = resp.json()
        if data["status"] in ("succeeded", "failed"):
            return data
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish within {timeout}s")


def test_register_rejects_hostile_url(
    client_and_store: tuple[TestClient, Store, IndexingService],
) -> None:
    client, _, indexer = client_and_store
    try:
        resp = client.post("/api/repositories", json={"url": "http://127.0.0.1/evil/repo"})
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "bad_request"
    finally:
        indexer.shutdown()


def test_end_to_end_register_index_poll_and_idempotency(
    fixture_repo: tuple[Path, str, str],
    client_and_store: tuple[TestClient, Store, IndexingService],
) -> None:
    _, _, expected_sha = fixture_repo
    client, store, indexer = client_and_store
    try:
        # 1. Register repository (and verify canonicalisation + idempotent re-register)
        reg = client.post(
            "/api/repositories", json={"url": "https://GitHub.com/Owner/Fixture.git/"}
        )
        assert reg.status_code == 201
        repo_data = reg.json()
        assert repo_data["canonical_url"] == "https://github.com/owner/fixture"
        repo_id = repo_data["id"]

        reg_again = client.post(
            "/api/repositories", json={"url": "https://github.com/owner/fixture"}
        )
        assert reg_again.status_code == 200
        assert reg_again.json()["id"] == repo_id

        # 2. Start indexing job
        start = client.post(f"/api/repositories/{repo_id}/index", json={"ref": "main"})
        assert start.status_code == 202
        start_data = start.json()
        assert start_data["commit_sha"] == expected_sha
        assert start_data["reused"] is False
        job_id = start_data["job_id"]
        revision_id = start_data["revision_id"]

        # 3. Poll GET /api/jobs/{id} until succeeded and inspect persisted skip report
        final = _poll_until_done(client, job_id)
        assert final["status"] == "succeeded"
        assert final["stage"] == "done"
        assert final["progress"] == 1.0
        assert final["revision_status"] == "ready"
        assert final["commit_sha"] == expected_sha
        assert final["error"] is None

        summary = final["scan_summary"]
        assert isinstance(summary, dict)
        assert summary["allowed_count"] == 2
        assert summary["skipped_count"] == 4  # .git, .env, logo.png, node_modules
        assert summary["languages"] == {"markdown": 1, "python": 1}
        assert summary["skip_counts"] == {
            "binary": 1,
            "excluded_dir": 2,
            "secret_file": 1,
        }

        skipped = final["skipped_files"]
        assert isinstance(skipped, list)
        skipped_map = {item["path"]: item["reason"] for item in skipped}
        assert skipped_map == {
            ".env": "secret_file",
            ".git": "excluded_dir",
            "logo.png": "binary",
            "node_modules": "excluded_dir",
        }

        # Verify revision was marked ready with indexed_at set in SQLite
        rev = store.get_revision(revision_id)
        assert rev.indexed_at is not None

        # 4. Second identical index call returns the EXACT same job and revision
        second = client.post(f"/api/repositories/{repo_id}/index", json={"ref": "main"})
        assert second.status_code == 200
        second_data = second.json()
        assert second_data["reused"] is True
        assert second_data["job_id"] == job_id
        assert second_data["revision_id"] == revision_id
        assert second_data["commit_sha"] == expected_sha
    finally:
        indexer.shutdown()


def test_index_unknown_repo_and_job_return_404(
    client_and_store: tuple[TestClient, Store, IndexingService],
) -> None:
    client, _, indexer = client_and_store
    try:
        r1 = client.post("/api/repositories/9999/index", json={"ref": "main"})
        assert r1.status_code == 404
        assert r1.json()["error"]["code"] == "not_found"

        r2 = client.get("/api/jobs/9999")
        assert r2.status_code == 404
        assert r2.json()["error"]["code"] == "not_found"
    finally:
        indexer.shutdown()


def test_index_invalid_and_missing_ref_return_structured_errors(
    client_and_store: tuple[TestClient, Store, IndexingService],
) -> None:
    client, _, indexer = client_and_store
    try:
        repo_id = client.post(
            "/api/repositories", json={"url": "https://github.com/owner/fixture"}
        ).json()["id"]

        bad_ref = client.post(f"/api/repositories/{repo_id}/index", json={"ref": "--evil"})
        assert bad_ref.status_code == 400
        assert bad_ref.json()["error"]["code"] == "bad_request"

        missing_ref = client.post(
            f"/api/repositories/{repo_id}/index", json={"ref": "nonexistent-branch"}
        )
        assert missing_ref.status_code == 404
        assert missing_ref.json()["error"]["code"] == "not_found"
    finally:
        indexer.shutdown()

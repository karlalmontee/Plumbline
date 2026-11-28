"""Tests for deterministic architectural revision diff and GET /api/diff (step 45)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from plumbline.api import create_app
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn, RevisionStatus
from plumbline.db.store import Store
from plumbline.graph.diff import compute_revision_diff
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "fixtures"


def _index_dir(store: Store, repo_id: int, root: Path, commit_sha: str) -> int:
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo_id,
            commit_sha=commit_sha,
            parser_version="0.6.0",
            config_hash="cfg-diff",
        )
    )
    report = scan_snapshot(root, ScanLimits())
    store.save_files_atomic(
        rev.id,
        [
            FileIn(
                revision_id=rev.id,
                path=af.path,
                language=af.language,
                size_bytes=af.size_bytes,
                content_hash=af.content_hash,
            )
            for af in report.allowed
        ],
    )
    registry = ParserRegistry([PythonTreeSitterParser()])
    results, coverage = parse_snapshot(root, report.allowed, registry)
    edges = collect_revision_edges(results, snapshot_root=root)
    store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in results})
    store.set_revision_parser_coverage(rev.id, coverage)
    persist_parsed_revision(store, rev.id, root, report.allowed, results, edges)
    store.set_revision_status(rev.id, RevisionStatus.READY)
    return rev.id


def test_revision_diff_detects_modules_edges_cycles_coupling_and_entry_points(
    tmp_path: Path,
) -> None:
    # Build two concrete fixture revisions of the same repository:
    # Base: pkg/core.py + pkg/alpha.py -> pkg/core.py (acyclic) + pkg/legacy.py
    # Head: pkg/legacy.py removed, pkg/beta.py added forming cycle alpha <-> beta,
    #       plus __main__.py entry point added and coupling shifted on pkg/alpha.py.
    base_dir = tmp_path / "base"
    head_dir = tmp_path / "head"
    (base_dir / "pkg").mkdir(parents=True)
    (head_dir / "pkg").mkdir(parents=True)

    (base_dir / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (base_dir / "pkg" / "core.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    (base_dir / "pkg" / "alpha.py").write_text(
        "from pkg.core import run\n\ndef start():\n    return run()\n",
        encoding="utf-8",
    )
    (base_dir / "pkg" / "legacy.py").write_text("def old():\n    return 0\n", encoding="utf-8")

    (head_dir / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (head_dir / "pkg" / "core.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    (head_dir / "pkg" / "alpha.py").write_text(
        "from pkg.core import run\nfrom pkg.beta import ping\n\n"
        "def start():\n    return run() + ping()\n",
        encoding="utf-8",
    )
    (head_dir / "pkg" / "beta.py").write_text(
        "from pkg.alpha import start\n\ndef ping():\n    return 2\n",
        encoding="utf-8",
    )
    (head_dir / "pkg" / "__main__.py").write_text(
        'from pkg.alpha import start\n\nif __name__ == "__main__":\n    start()\n',
        encoding="utf-8",
    )

    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/diff", display_name="owner/diff")
    )
    base_id = _index_dir(store, repo.id, base_dir, "1" * 40)
    head_id = _index_dir(store, repo.id, head_dir, "2" * 40)

    diff1 = compute_revision_diff(store, base_id, head_id)
    diff2 = compute_revision_diff(store, base_id, head_id)
    assert diff1 == diff2  # Strictly deterministic

    assert "pkg.beta" in diff1.added_modules
    assert "pkg.__main__" in diff1.added_modules
    assert "pkg.legacy" in diff1.removed_modules

    assert len(diff1.new_cycles) == 1
    assert set(diff1.new_cycles[0].members) == {"pkg.alpha", "pkg.beta"}
    assert len(diff1.resolved_cycles) == 0

    # Reversed direction reports the cycle as resolved
    rev_diff = compute_revision_diff(store, head_id, base_id)
    assert len(rev_diff.resolved_cycles) == 1
    assert len(rev_diff.new_cycles) == 0

    # Coupling shifted on pkg.alpha (gained fan-in from beta & __main__ and fan-out to beta)
    alpha_shift = next((s for s in diff1.coupling_shifts if s.module_name == "pkg.alpha"), None)
    assert alpha_shift is not None
    assert alpha_shift.delta_fan_in > 0
    assert alpha_shift.delta_fan_out > 0

    # Entry point added in head (__main__)
    assert any(
        ep.kind == "main" and ep.path == "pkg/__main__.py" for ep in diff1.added_entry_points
    )
    assert len(diff1.edge_deltas_by_type) >= 1


def test_get_diff_endpoint_between_two_fixture_revisions() -> None:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/fixdiff", display_name="owner/fixdiff")
    )
    base_id = _index_dir(store, repo.id, FIXTURES_DIR / "py_basic", "a" * 40)
    head_id = _index_dir(store, repo.id, FIXTURES_DIR / "py_cycle", "b" * 40)

    app = create_app(store=store)
    client = TestClient(app)

    res = client.get("/api/diff", params={"base": base_id, "head": head_id})
    assert res.status_code == 200
    body = res.json()
    assert body["base_revision_id"] == base_id
    assert body["head_revision_id"] == head_id
    assert body["base_commit_sha"] == "a" * 40
    assert body["head_commit_sha"] == "b" * 40
    assert len(body["new_cycles"]) >= 1
    assert body["added_edge_count"] == len(body["added_edges"])
    assert body["removed_edge_count"] == len(body["removed_edges"])

    # Missing revision returns structured 404
    missing = client.get("/api/diff", params={"base": base_id, "head": 99999})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"

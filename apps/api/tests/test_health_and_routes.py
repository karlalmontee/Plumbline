"""Tests for architecture health metrics and /overview, /graph, /health endpoints (step 17)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from plumbline.api import create_app
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn, RevisionStatus
from plumbline.db.store import Store
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "fixtures"
PY_BASIC_ROOT = FIXTURES_DIR / "py_basic"
PY_CYCLE_ROOT = FIXTURES_DIR / "py_cycle"


def _index_fixture_into_store(store: Store, fixture_root: Path, sha_char: str) -> int:
    repo = store.add_repository(
        RepositoryIn(
            canonical_url=f"https://github.com/owner/{fixture_root.name}",
            display_name=f"owner/{fixture_root.name}",
        )
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha=sha_char * 40,
            parser_version="0.3.0",
            config_hash=f"cfg-{fixture_root.name}",
        )
    )
    report = scan_snapshot(fixture_root, ScanLimits())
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
    results, coverage = parse_snapshot(fixture_root, report.allowed, registry)
    edges = collect_revision_edges(results)
    store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in results})
    store.set_revision_parser_coverage(rev.id, coverage)
    persist_parsed_revision(store, rev.id, fixture_root, report.allowed, results, edges)
    store.set_revision_status(rev.id, RevisionStatus.READY)
    return rev.id


def test_overview_graph_and_health_endpoints_on_py_basic() -> None:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    rev_id = _index_fixture_into_store(store, PY_BASIC_ROOT, "a")
    client = TestClient(create_app(store=store))

    # 1. GET /api/revisions/{id}/overview
    ov_resp = client.get(f"/api/revisions/{rev_id}/overview")
    assert ov_resp.status_code == 200
    ov = ov_resp.json()
    assert ov["revision_id"] == rev_id
    assert ov["status"] == "ready"
    assert ov["file_count"] == 4
    assert ov["languages"] == {"markdown": 1, "python": 3}
    mod_names = [m["module_name"] for m in ov["modules"]]
    assert mod_names == ["pkg", "pkg.service", "pkg.utils"]

    # 2. GET /api/revisions/{id}/health (py_basic has no import cycles)
    hl_resp = client.get(f"/api/revisions/{rev_id}/health")
    assert hl_resp.status_code == 200
    hl = hl_resp.json()
    assert hl["revision_id"] == rev_id
    assert hl["module_count"] == 3
    assert hl["cycle_count"] == 0
    assert hl["cycles"] == []

    # 3. GET /api/revisions/{id}/graph across all 3 levels
    for level, expected_min_nodes in (("module", 3), ("file", 4), ("symbol", 10)):
        gr_resp = client.get(f"/api/revisions/{rev_id}/graph", params={"level": level})
        assert gr_resp.status_code == 200
        gr = gr_resp.json()
        assert gr["level"] == level
        assert gr["truncated"] is False
        assert gr["total_nodes"] >= expected_min_nodes
        assert len(gr["nodes"]) == gr["total_nodes"]


def test_cycle_coupling_entry_points_and_node_cap_on_py_cycle() -> None:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    rev_id = _index_fixture_into_store(store, PY_CYCLE_ROOT, "b")
    client = TestClient(create_app(store=store))

    # 1. Health endpoint detects the deliberate import cycle pkg.alpha <-> pkg.beta
    hl_resp = client.get(f"/api/revisions/{rev_id}/health")
    assert hl_resp.status_code == 200
    hl = hl_resp.json()
    assert hl["cycle_count"] == 1
    cycle = hl["cycles"][0]
    assert cycle["members"] == ["pkg.alpha", "pkg.beta"]
    assert cycle["shortest_cycle"] == ["pkg.alpha", "pkg.beta", "pkg.alpha"]

    # Verify fan-in, fan-out, and instability metrics per module
    by_mod = {m["module_name"]: m for m in hl["modules"]}
    # pkg.core has incoming dependencies from pkg.alpha and pkg.server, and 0 outgoing
    assert by_mod["pkg.core"]["fan_in"] == 2
    assert by_mod["pkg.core"]["fan_out"] == 0
    assert by_mod["pkg.core"]["instability"] == 0.0

    # pkg.__main__ depends on pkg.cli and nothing depends on it -> instability 1.0
    assert by_mod["pkg.__main__"]["fan_in"] == 0
    assert by_mod["pkg.__main__"]["fan_out"] == 1
    assert by_mod["pkg.__main__"]["instability"] == 1.0

    # pkg.alpha has fan_in=2 (pkg.beta, pkg.cli) and fan_out=2 (pkg.beta, pkg.core) -> I=0.5
    assert by_mod["pkg.alpha"]["fan_in"] == 2
    assert by_mod["pkg.alpha"]["fan_out"] == 2
    assert by_mod["pkg.alpha"]["instability"] == 0.5

    # Entry points include __main__, CLI, and framework app object
    ep_kinds = {ep["kind"] for ep in hl["entry_points"]}
    assert "main" in ep_kinds
    assert "cli" in ep_kinds
    assert "framework_app" in ep_kinds

    # 2. Overview endpoint returns the module map and entry points
    ov_resp = client.get(f"/api/revisions/{rev_id}/overview")
    assert ov_resp.status_code == 200
    ov = ov_resp.json()
    ov_mods = {m["module_name"]: m for m in ov["modules"]}
    assert "pkg.beta" in ov_mods["pkg.alpha"]["imports"]
    assert "pkg.alpha" in ov_mods["pkg.beta"]["imports"]
    assert len(ov["entry_points"]) == len(hl["entry_points"])

    # 3. Graph endpoint enforces max_nodes cap and filters edges to kept nodes
    capped = client.get(
        f"/api/revisions/{rev_id}/graph",
        params={"level": "symbol", "max_nodes": 4},
    )
    assert capped.status_code == 200
    c_data = capped.json()
    assert c_data["truncated"] is True
    assert c_data["node_cap"] == 4
    assert c_data["total_nodes"] > 4
    assert len(c_data["nodes"]) == 4
    kept_ids = {n["id"] for n in c_data["nodes"]}
    for edge in c_data["edges"]:
        assert edge["source"] in kept_ids
        assert edge["target"] in kept_ids


def test_graph_endpoints_return_404_for_unknown_revision() -> None:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    client = TestClient(create_app(store=store))

    for suffix in ("overview", "graph", "health"):
        resp = client.get(f"/api/revisions/9999/{suffix}")
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "not_found"

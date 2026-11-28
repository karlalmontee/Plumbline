"""End-to-end tests for the Typer CLI without the HTTP server (step 46)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from typer.testing import CliRunner

from plumbline.cli import app
from plumbline.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[3]
PY_BASIC_FIXTURE = REPO_ROOT / "fixtures" / "py_basic"
PY_CYCLE_FIXTURE = REPO_ROOT / "fixtures" / "py_cycle"
TS_BASIC_FIXTURE = REPO_ROOT / "fixtures" / "ts_basic"

runner = CliRunner()


def test_cli_index_health_impact_ask_end_to_end_without_http(tmp_path: Path) -> None:
    db_path = tmp_path / "plumbline.db"

    # 1. Index local fixture repo (no HTTP server, no network)
    idx_res = runner.invoke(
        app,
        ["index", str(PY_BASIC_FIXTURE), "--db", str(db_path), "--json"],
    )
    assert idx_res.exit_code == 0, idx_res.output
    idx_data = json.loads(idx_res.output)
    assert idx_data["status"] == "ready"
    assert idx_data["revision_id"] == 1
    assert len(idx_data["commit_sha"]) == 40
    assert idx_data["file_count"] >= 3
    assert idx_data["symbol_count"] >= 4
    assert idx_data["edge_count"] >= 1
    assert idx_data["reused"] is False

    # Re-indexing the same unmodified directory reuses the existing revision idempotently
    idx_again = runner.invoke(
        app,
        ["index", str(PY_BASIC_FIXTURE), "--db", str(db_path), "--json"],
    )
    assert idx_again.exit_code == 0, idx_again.output
    assert json.loads(idx_again.output)["reused"] is True

    # 2. Health check on latest ready revision (no --revision needed)
    health_res = runner.invoke(app, ["health", "--db", str(db_path), "--json"])
    assert health_res.exit_code == 0, health_res.output
    health_data = json.loads(health_res.output)
    assert health_data["revision_id"] == 1
    assert health_data["module_count"] >= 3
    assert health_data["cycle_count"] == 0

    # Human-readable health output also succeeds
    health_text = runner.invoke(app, ["health", "--db", str(db_path)])
    assert health_text.exit_code == 0, health_text.output
    assert "Architecture Health" in health_text.output

    # 3. Impact analysis on a symbol in fixtures/py_basic
    impact_res = runner.invoke(
        app,
        [
            "impact",
            "--symbol",
            "pkg.utils.outer.inner",
            "--depth",
            "2",
            "--db",
            str(db_path),
            "--json",
        ],
    )
    assert impact_res.exit_code == 0, impact_res.output
    impact_data = json.loads(impact_res.output)
    assert impact_data["target"] == "pkg.utils.outer.inner"
    assert impact_data["tier_counts"]["direct_reference"] >= 1
    assert set(impact_data["tiers"].keys()) == {
        "direct_reference",
        "import_dependency",
        "type_relation",
        "heuristic_reference",
        "historical_co_change",
    }

    # Human-readable impact output includes the static-analysis caveat
    impact_text = runner.invoke(
        app,
        ["impact", "--path", "pkg/utils.py", "--db", str(db_path)],
    )
    assert impact_text.exit_code == 0, impact_text.output
    assert "Static analysis cannot guarantee completeness" in impact_text.output

    # 4. Ask using deterministic offline mock provider (exercises real toolbox + ClaimVerifier)
    ask_res = runner.invoke(
        app,
        [
            "ask",
            "How does AuthService.login work?",
            "--provider",
            "mock",
            "--snapshot",
            str(PY_BASIC_FIXTURE),
            "--db",
            str(db_path),
            "--json",
        ],
    )
    assert ask_res.exit_code == 0, ask_res.output
    ask_data = json.loads(ask_res.output)
    assert ask_data["revision_id"] == 1
    assert ask_data["cached"] is False
    assert ask_data["tool_calls_used"] >= 1
    assert ask_data["claims"]
    assert any(c["status"] == "verified" for c in ask_data["claims"])

    # Second identical ask hits the SQLite answer cache
    ask_cached = runner.invoke(
        app,
        [
            "ask",
            "How does AuthService.login work?",
            "--provider",
            "mock",
            "--db",
            str(db_path),
            "--json",
        ],
    )
    assert ask_cached.exit_code == 0, ask_cached.output
    assert json.loads(ask_cached.output)["cached"] is True


def test_cli_diff_between_two_indexed_revisions(tmp_path: Path) -> None:
    db_path = tmp_path / "diff.db"
    v1_dir = tmp_path / "repo_v1"
    v2_dir = tmp_path / "repo_v2"
    shutil.copytree(PY_BASIC_FIXTURE, v1_dir)
    shutil.copytree(PY_BASIC_FIXTURE, v2_dir)

    # Modify v2 by adding a new module that imports pkg.utils
    (v2_dir / "pkg" / "extra.py").write_text(
        "from pkg.utils import add\n\ndef double(x: int) -> int:\n    return add(x, x)\n",
        encoding="utf-8",
    )

    r1 = runner.invoke(
        app,
        ["index", str(v1_dir), "--commit-sha", "1" * 40, "--db", str(db_path), "--json"],
    )
    r2 = runner.invoke(
        app,
        ["index", str(v2_dir), "--commit-sha", "2" * 40, "--db", str(db_path), "--json"],
    )
    assert r1.exit_code == 0, r1.output
    assert r2.exit_code == 0, r2.output
    rev1 = json.loads(r1.output)["revision_id"]
    rev2 = json.loads(r2.output)["revision_id"]

    diff_res = runner.invoke(
        app,
        ["diff", "--base", str(rev1), "--head", str(rev2), "--db", str(db_path), "--json"],
    )
    assert diff_res.exit_code == 0, diff_res.output
    diff_data = json.loads(diff_res.output)
    assert diff_data["base_revision_id"] == rev1
    assert diff_data["head_revision_id"] == rev2
    assert "pkg.extra" in diff_data["added_modules"]
    assert diff_data["added_edge_count"] >= 1

    # Human-readable diff also works
    diff_text = runner.invoke(
        app,
        ["diff", "--base", str(rev1), "--head", str(rev2), "--db", str(db_path)],
    )
    assert diff_text.exit_code == 0, diff_text.output
    assert "Architectural Diff" in diff_text.output
    assert "pkg.extra" in diff_text.output


def test_cli_detects_cycles_and_supports_typescript_fixtures(tmp_path: Path) -> None:
    db_path = tmp_path / "multi.db"

    cycle_idx = runner.invoke(app, ["index", str(PY_CYCLE_FIXTURE), "--db", str(db_path), "--json"])
    assert cycle_idx.exit_code == 0, cycle_idx.output
    cycle_rev = json.loads(cycle_idx.output)["revision_id"]

    cycle_health = runner.invoke(
        app,
        ["health", "--revision", str(cycle_rev), "--db", str(db_path), "--json"],
    )
    assert cycle_health.exit_code == 0, cycle_health.output
    assert json.loads(cycle_health.output)["cycle_count"] >= 1

    ts_idx = runner.invoke(app, ["index", str(TS_BASIC_FIXTURE), "--db", str(db_path), "--json"])
    assert ts_idx.exit_code == 0, ts_idx.output
    ts_data = json.loads(ts_idx.output)
    assert ts_data["status"] == "ready"
    assert ts_data["languages"].get("typescript", 0) >= 1


def test_cli_validation_errors_and_programmatic_main(tmp_path: Path) -> None:
    db_path = tmp_path / "err.db"

    # Reject invalid URL
    bad_url = runner.invoke(app, ["index", "http://127.0.0.1/private/repo", "--db", str(db_path)])
    assert bad_url.exit_code == 2

    # Require at least one target for impact
    no_target = runner.invoke(app, ["impact", "--db", str(db_path)])
    assert no_target.exit_code == 2

    # Programmatic main() returns 0 on valid invocation
    rc = cli_main(["index", str(PY_BASIC_FIXTURE), "--db", str(db_path)])
    assert rc == 0

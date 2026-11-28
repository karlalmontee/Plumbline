"""Tests for the optional GitHub Action PR blast-radius comment generator (step 48)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import yaml
from typer.testing import CliRunner

from plumbline.action import (
    PR_COMMENT_MARKER,
    analyze_pr_blast_radius,
    render_pr_comment_markdown,
)
from plumbline.cli import app

REPO_ROOT = Path(__file__).resolve().parents[3]
PY_BASIC_FIXTURE = REPO_ROOT / "fixtures" / "py_basic"
ACTION_YML_PATH = REPO_ROOT / ".github" / "actions" / "plumbline-pr-blast-radius" / "action.yml"

runner = CliRunner()


def _prepare_base_and_head(tmp_path: Path) -> tuple[Path, Path]:
    base_dir = tmp_path / "base"
    head_dir = tmp_path / "head"
    shutil.copytree(PY_BASIC_FIXTURE, base_dir)
    shutil.copytree(PY_BASIC_FIXTURE, head_dir)

    # Modify pkg/utils.py and add a new caller module pkg/caller.py
    utils_path = head_dir / "pkg" / "utils.py"
    utils_path.write_text(
        utils_path.read_text(encoding="utf-8")
        + "\n\ndef triple(x: int) -> int:\n    return add(x, add(x, x))\n",
        encoding="utf-8",
    )
    (head_dir / "pkg" / "caller.py").write_text(
        "from pkg.utils import add\n\ndef compute(n: int) -> int:\n    return add(n, 1)\n",
        encoding="utf-8",
    )
    return base_dir, head_dir


def test_pr_blast_radius_report_and_markdown_rendering(tmp_path: Path) -> None:
    base_dir, head_dir = _prepare_base_and_head(tmp_path)

    report = analyze_pr_blast_radius(
        base_dir,
        head_dir,
        base_sha="a" * 40,
        head_sha="b" * 40,
        depth=2,
    )

    assert report.base_sha == "a" * 40
    assert report.head_sha == "b" * 40
    assert "pkg/utils.py" in report.changed_files
    assert "pkg/caller.py" in report.changed_files
    assert "pkg.caller" in report.diff.added_modules
    assert report.aggregate_tier_counts["direct_reference"] >= 1

    md = render_pr_comment_markdown(report)
    assert md.startswith(PR_COMMENT_MARKER)
    assert "Plumbline PR Blast Radius & Architectural Diff" in md
    assert "aaaaaaaaaaaa" in md
    assert "bbbbbbbbbbbb" in md
    assert "Direct Reference" in md
    assert "Historical Co-Change" in md
    assert "Static analysis cannot guarantee completeness" in md
    assert "`pkg.caller`" in md


def test_cli_pr_comment_dry_run_prints_without_posting(tmp_path: Path) -> None:
    base_dir, head_dir = _prepare_base_and_head(tmp_path)
    out_file = tmp_path / "comment.md"

    res = runner.invoke(
        app,
        [
            "pr-comment",
            "--base-dir",
            str(base_dir),
            "--head-dir",
            str(head_dir),
            "--base-sha",
            "1" * 40,
            "--head-sha",
            "2" * 40,
            "--depth",
            "2",
            "--dry-run",
            "--output",
            str(out_file),
        ],
    )
    assert res.exit_code == 0, res.output
    assert PR_COMMENT_MARKER in res.output
    assert "Plumbline PR Blast Radius & Architectural Diff" in res.output
    assert out_file.is_file()
    assert out_file.read_text(encoding="utf-8") == res.output

    # JSON mode also works cleanly offline
    json_res = runner.invoke(
        app,
        [
            "pr-comment",
            "--base-dir",
            str(base_dir),
            "--head-dir",
            str(head_dir),
            "--dry-run",
            "--json",
        ],
    )
    assert json_res.exit_code == 0, json_res.output
    payload = json.loads(json_res.output)
    assert "pkg.caller" in payload["diff"]["added_modules"]
    assert payload["aggregate_tier_counts"]["direct_reference"] >= 1


def test_github_action_manifest_is_valid_yaml() -> None:
    assert ACTION_YML_PATH.is_file()
    manifest = yaml.safe_load(ACTION_YML_PATH.read_text(encoding="utf-8"))
    assert manifest["runs"]["using"] == "composite"
    assert {"base-sha", "head-sha", "depth", "dry-run", "github-token"}.issubset(
        manifest["inputs"].keys()
    )
    assert manifest["inputs"]["dry-run"]["default"] == "true"

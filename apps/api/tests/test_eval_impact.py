"""Unit tests for Step 36 history-based impact validation and CLI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from plumbline.cli import main as cli_main
from plumbline.eval.impact_validation import (
    IMPACT_VALIDATION_CAVEAT,
    parse_commit_changed_lines,
    validate_impact_against_history,
    write_impact_validation_outputs,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(  # noqa: S603 - test-only git fixture
        ["git", *args],  # noqa: S607
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _create_scripted_git_repo(tmp_path: Path) -> tuple[Path, str]:
    """Create a real git repo with training history + evaluation function-change commits."""
    repo = tmp_path / "hist_repo"
    (repo / "pkg").mkdir(parents=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test Author")
    _git(repo, "config", "user.email", "test@example.com")

    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "billing.py").write_text(
        "def compute(x: int) -> int:\n    return x + 1\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "runner.py").write_text(
        "from pkg.billing import compute\n\ndef run(x: int) -> int:\n    return compute(x)\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "docs_note.py").write_text(
        "NOTE = 'v0'\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Hist Repo\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial commit")

    # 3 older commits co-changing pkg/billing.py and pkg/docs_note.py (co-change training slice)
    for idx in range(1, 4):
        (repo / "pkg" / "billing.py").write_text(
            f"def compute(x: int) -> int:\n    return x + {idx}\n",
            encoding="utf-8",
        )
        (repo / "pkg" / "docs_note.py").write_text(
            f"NOTE = 'v{idx}'\n",
            encoding="utf-8",
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", f"co-change {idx}")

    # 2 recent evaluation commits: change compute() alongside pkg/runner.py + unrelated README.md
    (repo / "pkg" / "billing.py").write_text(
        "def compute(x: int, scale: int = 1) -> int:\n    return x * scale + 4\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "runner.py").write_text(
        "from pkg.billing import compute\n\n"
        "def run(x: int) -> int:\n"
        "    return compute(x, scale=2)\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Hist Repo v2\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "add scale param to compute and update runner + readme")

    (repo / "pkg" / "billing.py").write_text(
        "def compute(x: int, scale: int = 1) -> int:\n    return x * scale + 5\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "docs_note.py").write_text(
        "NOTE = 'v5'\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "update compute constant and docs_note")

    head_sha = _git(repo, "rev-parse", "HEAD")
    return repo, head_sha


def test_parse_commit_changed_lines() -> None:
    raw = (
        "__PLUMBLINE_DIFF_COMMIT__\x1f" + "a" * 40 + "\n"
        "+++ b/pkg/core.py\n"
        "@@ -1,2 +1,3 @@\n"
        "+++ b/pkg/caller.py\n"
        "@@ -4 +4 @@\n"
    )
    parsed = parse_commit_changed_lines(raw)
    assert len(parsed) == 1
    sha, files = parsed[0]
    assert sha == "a" * 40
    assert files == {"pkg/core.py": [(1, 3)], "pkg/caller.py": [(4, 4)]}


def test_validate_impact_against_scripted_history_and_cli(tmp_path: Path) -> None:
    repo, head_sha = _create_scripted_git_repo(tmp_path)

    report = validate_impact_against_history(
        repo,
        repo_name="hist_repo",
        canonical_url="https://github.com/example/hist_repo",
        commit_sha=head_sha,
        max_depth=2,
        eval_commits=2,
        cochange_history_commits=10,
        min_cochange_support=2,
    )

    assert report.commits_scanned == 2
    assert report.commits_evaluated == 2
    assert report.temporal_split_mode == "chronological_holdout_no_leakage"
    assert report.caveat == IMPACT_VALIDATION_CAVEAT
    assert len(report.limitations) >= 2

    # Direct reference predicts pkg/caller.py (TP=1 out of 2 evaluated commits -> micro P = 0.5)
    dr = report.per_tier["direct_reference"]
    assert dr.true_positives == 1
    assert dr.predicted_total == 2
    assert dr.micro_precision == 0.5
    assert dr.ground_truth_total == 3  # commit1: caller+README (2), commit2: docs_note (1)

    # Historical co-change predicts pkg/docs_note.py (TP=1 on commit2)
    hc = report.per_tier["historical_co_change"]
    assert hc.true_positives == 1
    assert hc.predicted_total == 2
    assert hc.micro_precision == 0.5

    # Verify CLI and artifact writing
    out_dir = tmp_path / "out"
    code = cli_main(
        [
            "eval-impact",
            "--repo-path",
            str(repo),
            "--repo-name",
            "hist_repo",
            "--canonical-url",
            "https://github.com/example/hist_repo",
            "--commit-sha",
            head_sha,
            "--eval-commits",
            "2",
            "--cochange-commits",
            "10",
            "--output-dir",
            str(out_dir),
        ]
    )
    assert code == 0
    json_path = out_dir / "impact.json"
    md_path = out_dir / "impact.md"
    assert json_path.is_file()
    assert md_path.is_file()

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["caveat"] == IMPACT_VALIDATION_CAVEAT
    assert "direct_reference" in payload["per_tier"]
    assert "historical_co_change" in payload["per_tier"]

    j2, m2 = write_impact_validation_outputs(report, tmp_path / "out2")
    assert j2.is_file() and m2.is_file()

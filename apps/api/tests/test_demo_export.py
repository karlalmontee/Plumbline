"""Tests for the static pre-indexed demo bundle exporter (step 42)."""

from __future__ import annotations

import json
from pathlib import Path

from plumbline.demo.export import export_demo_bundle

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_export_demo_bundle_writes_labeled_json_artifacts(tmp_path: Path) -> None:
    summary = export_demo_bundle(REPO_ROOT, tmp_path)
    assert summary.repo_ids == ("py_basic", "py_cycle")
    assert summary.files_written >= 16

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["repos"]) == 2
    assert "measured" in manifest["labels"]
    assert "illustrative" in manifest["labels"]

    # Overview, graph, health, files, impacts are labeled measured
    ov = json.loads((tmp_path / "py_basic" / "overview.json").read_text(encoding="utf-8"))
    assert ov["demo_label"] == "measured"
    assert ov["data"]["symbol_count"] > 0

    g_mod = json.loads((tmp_path / "py_basic" / "graph-module.json").read_text(encoding="utf-8"))
    assert g_mod["demo_label"] == "measured"
    assert len(g_mod["data"]["nodes"]) > 0

    files_bundle = json.loads((tmp_path / "py_basic" / "files.json").read_text(encoding="utf-8"))
    assert files_bundle["demo_label"] == "measured"
    assert "pkg/service.py" in files_bundle["files"]

    # Answers are explicitly labeled illustrative with measured verifier results
    answers = json.loads((tmp_path / "py_basic" / "answers.json").read_text(encoding="utf-8"))
    assert len(answers["items"]) >= 1
    first_ans = answers["items"][0]
    assert first_ans["demo_label"] == "illustrative"
    assert first_ans["verifier_label"] == "measured"
    statuses = {c["status"] for c in first_ans["response"]["claims"]}
    assert "verified" in statuses
    assert "unverified" in statuses

    # Cycle fixture reports real import cycle in health.json
    cycle_health = json.loads((tmp_path / "py_cycle" / "health.json").read_text(encoding="utf-8"))
    assert cycle_health["demo_label"] == "measured"
    assert cycle_health["data"]["cycle_count"] >= 1

    # Eval summary is present and labeled measured
    eval_bundle = json.loads((tmp_path / "eval.json").read_text(encoding="utf-8"))
    assert eval_bundle["demo_label"] == "measured"

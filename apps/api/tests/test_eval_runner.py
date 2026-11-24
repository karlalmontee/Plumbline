"""Offline tests for the eval runner and repopilot eval CLI (step 23)."""

from __future__ import annotations

import json
from pathlib import Path

from plumbline.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[3]
PY_BASIC_ROOT = REPO_ROOT / "fixtures" / "py_basic"


def _write_fixture_dataset(path: Path) -> Path:
    path.write_text(
        """version: 1
repo_name: py_basic
canonical_url: https://github.com/owner/py_basic
commit_sha: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
description: Offline synthetic benchmark over fixtures/py_basic.
questions:
  - id: q1
    split: dev
    answerable: true
    question: "How does AuthService.login issue a token for a username?"
    expected_files:
      - pkg/service.py
    expected_symbols:
      - pkg.service.AuthService.login
    required_citation_spans:
      - path: pkg/service.py
        start_line: 12
        end_line: 19
        symbol: pkg.service.AuthService.login
        needs_review: false
  - id: q2
    split: dev
    answerable: true
    question: "Where is fetch_value defined to fetch a value asynchronously?"
    expected_files:
      - pkg/utils.py
    expected_symbols:
      - pkg.utils.fetch_value
    required_citation_spans:
      - path: pkg/utils.py
        start_line: 11
        end_line: 13
        symbol: pkg.utils.fetch_value
        needs_review: false
  - id: q3
    split: dev
    answerable: false
    question: "Where is the GraphQL resolver implemented?"
    expected_files: []
    expected_symbols: []
    required_citation_spans: []
""",
        encoding="utf-8",
    )
    return path


def test_repopilot_eval_cli_runs_naive_and_lexical_reproducibly_offline(tmp_path: Path) -> None:
    dataset_path = _write_fixture_dataset(tmp_path / "bench.yaml")
    out_dir = tmp_path / "results"

    for cfg in ("naive", "lexical"):
        rc = cli_main(
            [
                "eval",
                "--config",
                cfg,
                "--split",
                "dev",
                "--dataset",
                str(dataset_path),
                "--checkout-dir",
                str(PY_BASIC_ROOT),
                "--output-dir",
                str(out_dir),
                "--offline",
            ]
        )
        assert rc == 0
        json_file = out_dir / f"{cfg}.json"
        md_file = out_dir / f"{cfg}.md"
        assert json_file.is_file()
        assert md_file.is_file()

        payload = json.loads(json_file.read_text(encoding="utf-8"))
        assert payload["config"] == cfg
        assert payload["split"] == "dev"
        assert payload["query_count"] == 2
        assert payload["unanswerable_count"] == 1
        assert payload["chunk_count"] >= 1
        assert 0.0 <= payload["file_metrics"]["recall_at_5"] <= 1.0
        assert 0.0 <= payload["file_metrics"]["recall_at_10"] <= 1.0
        assert 0.0 <= payload["file_metrics"]["mrr"] <= 1.0
        assert f"| `{cfg}` | file |" in md_file.read_text(encoding="utf-8")

    # Reproducibility: running lexical twice yields identical deterministic retrieval scores
    first = json.loads((out_dir / "lexical.json").read_text(encoding="utf-8"))
    rc2 = cli_main(
        [
            "eval",
            "--config",
            "lexical",
            "--split",
            "dev",
            "--dataset",
            str(dataset_path),
            "--checkout-dir",
            str(PY_BASIC_ROOT),
            "--output-dir",
            str(out_dir),
            "--offline",
        ]
    )
    assert rc2 == 0
    second = json.loads((out_dir / "lexical.json").read_text(encoding="utf-8"))
    assert first["file_metrics"] == second["file_metrics"]
    assert first["symbol_metrics"] == second["symbol_metrics"]
    assert first["chunk_count"] == second["chunk_count"]
    assert first["per_query"] == second["per_query"]
    assert second["symbol_metrics"]["mrr"] == 1.0


def test_ablation_cli_runs_configs_a_to_f_and_writes_table_and_png(tmp_path: Path) -> None:
    dataset_path = _write_fixture_dataset(tmp_path / "bench.yaml")
    out_dir = tmp_path / "ablation_results"
    cache_dir = tmp_path / "cache" / "repos"

    rc = cli_main(
        [
            "ablation",
            "--split",
            "dev",
            "--dataset",
            str(dataset_path),
            "--checkout-dir",
            str(PY_BASIC_ROOT),
            "--cache-dir",
            str(cache_dir),
            "--output-dir",
            str(out_dir),
            "--offline",
            "--embedder-mode",
            "fake",
        ]
    )
    assert rc == 0

    for cfg in ("naive", "lexical", "vector", "hybrid", "hybrid_graph", "hybrid_graph_code"):
        cfg_json = out_dir / f"{cfg}.json"
        assert cfg_json.is_file()
        data = json.loads(cfg_json.read_text(encoding="utf-8"))
        assert data["config"] == cfg
        assert data["index_time_ms"] >= 0.0
        assert data["p50_latency_ms"] >= 0.0
        assert data["p95_latency_ms"] >= 0.0

    summary_json = out_dir / "ablation_dev.json"
    summary_md = out_dir / "ablation_dev.md"
    chart_png = out_dir / "ablation_dev.png"

    assert summary_json.is_file()
    assert len(json.loads(summary_json.read_text(encoding="utf-8"))["results"]) == 6
    md_text = summary_md.read_text(encoding="utf-8")
    assert "A. Naive baseline" in md_text
    assert "F. E + code embed" in md_text

    png_bytes = chart_png.read_bytes()
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png_bytes) > 1000

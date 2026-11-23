"""Tests for the labelled resolution benchmark and per-method metrics (step 14)."""

from __future__ import annotations

import json
from pathlib import Path

from plumbline.parser import PythonTreeSitterParser
from plumbline.resolver.benchmark import (
    ALL_METHODS,
    format_report_table,
    load_labels,
    run_resolution_benchmark,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
LABELS_PATH = REPO_ROOT / "eval" / "resolution" / "labels.yaml"


def test_labels_yaml_has_valid_schema_and_matches_real_call_sites() -> None:
    fixture_rel, sites = load_labels(LABELS_PATH)
    assert len(sites) >= 40

    ids = [s.id for s in sites]
    assert len(ids) == len(set(ids)), "duplicate call site IDs in labels.yaml"

    fixture_dir = REPO_ROOT / fixture_rel
    parser = PythonTreeSitterParser()
    extracted_keys: set[tuple[str, int, str, str]] = set()
    for py_file in sorted(fixture_dir.rglob("*.py")):
        rel = py_file.relative_to(fixture_dir).as_posix()
        parsed = parser.parse(rel, py_file.read_bytes())
        for call in parsed.calls:
            extracted_keys.add((rel, call.start_line, call.enclosing_symbol, call.callee_expr))

    for site in sites:
        key = (site.path, site.line, site.caller, site.callee_expr)
        assert key in extracted_keys, f"label {site.id} does not match any parsed call: {key}"


def test_resolution_benchmark_produces_per_method_metrics_and_json(tmp_path: Path) -> None:
    out_json = tmp_path / "resolution.json"
    report = run_resolution_benchmark(LABELS_PATH, REPO_ROOT, output_path=out_json)

    assert report.total_sites >= 40
    assert out_json.exists()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["total_sites"] == report.total_sites

    methods_seen = {m.method for m in report.per_method}
    assert methods_seen == set(ALL_METHODS)

    for m in report.per_method:
        assert m.support >= 2, f"expected >= 2 labelled sites for {m.method}"
        if m.precision is not None:
            assert 0.0 <= m.precision <= 1.0
        if m.recall is not None:
            assert 0.0 <= m.recall <= 1.0

    table = format_report_table(report)
    assert "local_scope" in table
    assert "inheritance" in table
    assert "textual" in table

"""Tests for benchmark YAML schema, starter questions, repo manifest, and offline indexer."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

from plumbline.eval import (
    BenchmarkDataset,
    BenchmarkQuestion,
    CitationSpan,
    load_benchmark_dataset,
    load_benchmark_repos,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
REPOS_MANIFEST_PATH = REPO_ROOT / "eval" / "benchmarks" / "repos.yaml"
FLASK_QUESTIONS_PATH = REPO_ROOT / "eval" / "benchmarks" / "flask_questions.yaml"
INDEX_SCRIPT_PATH = REPO_ROOT / "scripts" / "index_benchmarks.py"
PY_BASIC_FIXTURE = REPO_ROOT / "fixtures" / "py_basic"


def test_repos_manifest_validates_and_pins_shas() -> None:
    manifest = load_benchmark_repos(REPOS_MANIFEST_PATH)
    assert len(manifest.repos) >= 2
    names = {r.name for r in manifest.repos}
    assert {"flask", "httpx", "click"}.issubset(names)
    flask = manifest.get("flask")
    assert flask.selected is True
    assert len(flask.commit_sha) == 40
    assert flask.canonical_url == "https://github.com/pallets/flask"


def test_flask_starter_questions_validate_and_flag_needs_review() -> None:
    manifest = load_benchmark_repos(REPOS_MANIFEST_PATH)
    dataset = load_benchmark_dataset(FLASK_QUESTIONS_PATH)

    assert dataset.repo_name == "flask"
    assert dataset.commit_sha == manifest.get("flask").commit_sha
    assert len(dataset.questions) >= 15

    # Split coverage: both dev and test splits populated
    assert len(dataset.by_split("dev")) >= 1
    assert len(dataset.by_split("test")) >= 1

    # At least 3 unanswerable questions
    unanswerable = dataset.unanswerable_questions()
    assert len(unanswerable) >= 3
    for q in unanswerable:
        assert q.expected_files == []
        assert q.expected_symbols == []
        assert q.required_citation_spans == []

    # Every expected citation span in the draft starter set is marked needs_review: true
    answerable = dataset.answerable_questions()
    assert len(answerable) >= 10
    total_spans = sum(len(q.required_citation_spans) for q in answerable)
    assert total_spans >= len(answerable)
    assert dataset.needs_review_span_count() == total_spans


def test_schema_rejects_invalid_questions_and_spans() -> None:
    # end_line < start_line
    with pytest.raises(ValidationError, match="end_line"):
        CitationSpan(path="src/app.py", start_line=20, end_line=10)

    # Path traversal rejected
    with pytest.raises(ValidationError, match="relative POSIX"):
        CitationSpan(path="../etc/passwd", start_line=1, end_line=2)

    # Answerable question without required_citation_spans
    with pytest.raises(ValidationError, match="required_citation_spans"):
        BenchmarkQuestion(
            id="q1",
            question="Where is foo?",
            split="dev",
            answerable=True,
            expected_files=["src/foo.py"],
            required_citation_spans=[],
        )

    # Unanswerable question with expected files/spans rejected
    with pytest.raises(ValidationError, match="unanswerable"):
        BenchmarkQuestion(
            id="q2",
            question="Where is non-existent bar?",
            split="test",
            answerable=False,
            expected_files=["src/bar.py"],
        )

    # Duplicate question IDs rejected
    span = CitationSpan(path="src/a.py", start_line=1, end_line=5, needs_review=True)
    q = BenchmarkQuestion(
        id="dup-1",
        question="Q?",
        split="dev",
        answerable=True,
        expected_files=["src/a.py"],
        required_citation_spans=[span],
    )
    with pytest.raises(ValidationError, match="duplicate question id"):
        BenchmarkDataset(
            repo_name="demo",
            canonical_url="https://github.com/owner/demo",
            commit_sha="a" * 40,
            questions=[q, q],
        )


def test_offline_indexer_script_indexes_cached_checkout(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("index_benchmarks", INDEX_SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    sha = "b" * 40
    manifest_file = tmp_path / "repos.yaml"
    manifest_file.write_text(
        f"version: 1\n"
        f"repos:\n"
        f"  - name: local_demo\n"
        f"    canonical_url: https://github.com/owner/local_demo\n"
        f"    commit_sha: {sha}\n"
        f"    ref_label: v0.1.0\n"
        f"    selected: true\n"
        f"    rationale: Offline fixture test.\n",
        encoding="utf-8",
    )

    # Populate cache directory with py_basic fixture (no network)
    cache_dir = tmp_path / "cache"
    checkout = cache_dir / "local_demo" / sha
    checkout.parent.mkdir(parents=True)
    for src in PY_BASIC_FIXTURE.rglob("*"):
        if src.is_file():
            dst = checkout / src.relative_to(PY_BASIC_FIXTURE)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())

    db_dir = tmp_path / "db"
    rc = mod.main(
        [
            "--manifest",
            str(manifest_file),
            "--cache-dir",
            str(cache_dir),
            "--db-dir",
            str(db_dir),
            "--offline",
        ]
    )
    assert rc == 0
    db_file = db_dir / f"local_demo-{sha[:12]}.sqlite"
    assert db_file.is_file()
    assert db_file.stat().st_size > 0

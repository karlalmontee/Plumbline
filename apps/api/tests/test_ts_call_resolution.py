"""Tests for TypeScript/JavaScript call resolution and TS resolution benchmark (step 44)."""

from __future__ import annotations

from pathlib import Path

from plumbline.db.models import EdgeOrigin, EdgeType, ResolutionMethod
from plumbline.eval.schema import load_benchmark_dataset, load_benchmark_repos
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import (
    JavaScriptTreeSitterParser,
    ParserRegistry,
    TypeScriptTreeSitterParser,
    parse_snapshot,
)
from plumbline.resolver import CallResolver
from plumbline.resolver.benchmark import run_resolution_benchmark

REPO_ROOT = Path(__file__).resolve().parents[3]
TS_BASIC_ROOT = REPO_ROOT / "fixtures" / "ts_basic"
TS_LABELS_PATH = REPO_ROOT / "eval" / "resolution" / "ts_labels.yaml"
KY_DATASET_PATH = REPO_ROOT / "eval" / "benchmarks" / "ky_questions.yaml"
REPOS_MANIFEST_PATH = REPO_ROOT / "eval" / "benchmarks" / "repos.yaml"


def test_ts_call_resolver_emits_provenance_tagged_calls_and_extends() -> None:
    report = scan_snapshot(TS_BASIC_ROOT, ScanLimits())
    registry = ParserRegistry([TypeScriptTreeSitterParser(), JavaScriptTreeSitterParser()])
    results, _cov = parse_snapshot(TS_BASIC_ROOT, report.allowed, registry)

    resolver = CallResolver(results, snapshot_root=TS_BASIC_ROOT)
    extends = resolver.resolve_extends()
    calls = resolver.resolve_all()

    assert any(
        e.source_symbol == "src.auth.service.AuthService"
        and e.target_symbol == "src.shared.types.BaseEntity"
        and e.edge_type is EdgeType.EXTENDS
        for e in extends
    )

    # Every CALLS edge must have origin=RESOLVER and a non-textual ResolutionMethod
    for edge in calls:
        if edge.edge_type is EdgeType.CALLS:
            assert edge.origin is EdgeOrigin.RESOLVER
            assert edge.resolution_method not in (None, ResolutionMethod.TEXTUAL)

    triples = {(e.source_symbol, e.target_symbol, e.edge_type, e.resolution_method) for e in calls}
    assert (
        "src.auth.service.AuthService.login",
        "src.auth.service.AuthService.formatAudit",
        EdgeType.CALLS,
        ResolutionMethod.SELF_METHOD,
    ) in triples
    assert (
        "src.auth.service.AuthService.formatAudit",
        "src.shared.types.BaseEntity.describe",
        EdgeType.CALLS,
        ResolutionMethod.INHERITANCE,
    ) in triples
    assert (
        "src.auth.service.AuthService.formatAudit",
        "src.shared.format.normalizeName",
        EdgeType.CALLS,
        ResolutionMethod.MODULE_ATTR,
    ) in triples
    assert (
        "src.app.LoginView",
        "src.shared.format.normalizeName",
        EdgeType.CALLS,
        ResolutionMethod.REEXPORT,
    ) in triples
    assert (
        "src.app.LoginView",
        "src.shared.types.BaseEntity.describe",
        EdgeType.REFERENCES,
        ResolutionMethod.TEXTUAL,
    ) in triples


def test_ts_resolution_benchmark_passes_all_labelled_sites(tmp_path: Path) -> None:
    out_json = tmp_path / "ts_resolution.json"
    report = run_resolution_benchmark(TS_LABELS_PATH, REPO_ROOT, output_path=out_json)
    assert report.total_sites == 13
    assert report.overall_precision == 1.0
    assert report.overall_recall == 1.0
    assert report.overall_tn == 2


def test_ky_ts_benchmark_dataset_and_manifest_validate() -> None:
    manifest = load_benchmark_repos(REPOS_MANIFEST_PATH)
    ky_ref = manifest.get("ky")
    assert ky_ref.selected is True
    assert ky_ref.canonical_url == "https://github.com/sindresorhus/ky"

    dataset = load_benchmark_dataset(KY_DATASET_PATH)
    assert dataset.repo_name == "ky"
    assert dataset.commit_sha == ky_ref.commit_sha
    assert len(dataset.by_split("dev")) == 6
    assert len(dataset.by_split("test")) == 4

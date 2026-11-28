"""Labelled call-resolution benchmark runner and per-method metrics (step 14)."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from plumbline.db.models import EdgeType, ResolutionMethod
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import (
    JavaScriptTreeSitterParser,
    ParseResult,
    ParserRegistry,
    PythonTreeSitterParser,
    TypeScriptTreeSitterParser,
)
from plumbline.resolver import CallResolver, ResolvedEdge

ALL_METHODS: tuple[str, ...] = tuple(m.value for m in ResolutionMethod)


@dataclass(frozen=True, slots=True)
class LabelledCallSite:
    """One hand-labelled call site from ``eval/resolution/labels.yaml``."""

    id: str
    path: str
    line: int
    caller: str
    callee_expr: str
    expected_target: str | None
    expected_edge_type: str | None
    expected_method: str | None
    notes: str = ""


@dataclass(frozen=True, slots=True)
class MethodMetrics:
    """Precision, recall and F1 for a single resolution method."""

    method: str
    support: int
    predicted: int
    tp: int
    fp: int
    fn: int
    precision: float | None
    recall: float | None
    f1: float | None


@dataclass(frozen=True, slots=True)
class SiteEvaluation:
    """Outcome for a single labelled call site."""

    id: str
    path: str
    line: int
    caller: str
    callee_expr: str
    expected_target: str | None
    expected_edge_type: str | None
    expected_method: str | None
    predicted_target: str | None
    predicted_edge_type: str | None
    predicted_method: str | None
    outcome: str  # "tp", "tn", "fp", "fn", "mismatch"


@dataclass(frozen=True, slots=True)
class BenchmarkReport:
    """Full resolution benchmark report written to ``eval/results/resolution.json``."""

    fixture_root: str
    labels_path: str
    total_sites: int
    overall_tp: int
    overall_fp: int
    overall_fn: int
    overall_tn: int
    overall_precision: float | None
    overall_recall: float | None
    per_method: tuple[MethodMetrics, ...]
    sites: tuple[SiteEvaluation, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fixture_root": self.fixture_root,
            "labels_path": self.labels_path,
            "total_sites": self.total_sites,
            "overall": {
                "tp": self.overall_tp,
                "fp": self.overall_fp,
                "fn": self.overall_fn,
                "tn": self.overall_tn,
                "precision": self.overall_precision,
                "recall": self.overall_recall,
            },
            "per_method": [asdict(m) for m in self.per_method],
            "sites": [asdict(s) for s in self.sites],
        }


def load_labels(labels_path: Path) -> tuple[str, list[LabelledCallSite]]:
    """Load and validate labelled call sites from YAML."""
    raw = yaml.safe_load(labels_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "fixture_root" not in raw or "call_sites" not in raw:
        raise ValueError(f"invalid labels YAML structure in {labels_path}")
    fixture_root = str(raw["fixture_root"])
    sites: list[LabelledCallSite] = []
    for entry in raw["call_sites"]:
        sites.append(
            LabelledCallSite(
                id=str(entry["id"]),
                path=str(entry["path"]),
                line=int(entry["line"]),
                caller=str(entry["caller"]),
                callee_expr=str(entry["callee_expr"]),
                expected_target=(
                    None if entry.get("expected_target") is None else str(entry["expected_target"])
                ),
                expected_edge_type=(
                    None
                    if entry.get("expected_edge_type") is None
                    else str(entry["expected_edge_type"])
                ),
                expected_method=(
                    None if entry.get("expected_method") is None else str(entry["expected_method"])
                ),
                notes=str(entry.get("notes", "")),
            )
        )
    return fixture_root, sites


def _ratio(num: int, den: int) -> float | None:
    return None if den == 0 else num / den


def _f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None or (precision + recall) == 0.0:
        return None
    return 2.0 * precision * recall / (precision + recall)


def run_resolution_benchmark(
    labels_path: Path,
    repo_root: Path,
    *,
    output_path: Path | None = None,
) -> BenchmarkReport:
    """Evaluate ``CallResolver`` on ``labels_path`` and optionally write JSON results."""
    fixture_rel, sites = load_labels(labels_path)
    fixture_dir = (repo_root / fixture_rel).resolve()

    registry = ParserRegistry(
        [
            PythonTreeSitterParser(),
            TypeScriptTreeSitterParser(),
            JavaScriptTreeSitterParser(),
        ]
    )
    scan_report = scan_snapshot(fixture_dir, ScanLimits())
    parse_results: list[ParseResult] = []
    for af in scan_report.allowed:
        lang_parser = registry.get(af.language) if af.language is not None else None
        if lang_parser is not None:
            parse_results.append(lang_parser.parse(af.path, (fixture_dir / af.path).read_bytes()))
    by_path = {res.path: res for res in parse_results}
    resolver = CallResolver(parse_results, snapshot_root=fixture_dir)

    # Resolve each extracted call individually so multiple calls on the same line
    # are matched cleanly by (path, line, caller, callee_expr).
    predicted_by_key: dict[tuple[str, int, str, str], list[ResolvedEdge]] = defaultdict(list)
    for res in parse_results:
        for call in res.calls:
            edges = resolver.resolve_call(res, call)
            key = (res.path, call.start_line, call.enclosing_symbol, call.callee_expr)
            predicted_by_key[key].extend(edges)

    method_tp: dict[str, int] = defaultdict(int)
    method_fp: dict[str, int] = defaultdict(int)
    method_fn: dict[str, int] = defaultdict(int)
    method_support: dict[str, int] = defaultdict(int)
    method_predicted: dict[str, int] = defaultdict(int)

    overall_tp = overall_fp = overall_fn = overall_tn = 0
    evaluations: list[SiteEvaluation] = []

    for site in sites:
        if site.path not in by_path:
            raise ValueError(f"labelled file {site.path!r} not found in {fixture_dir}")

        key = (site.path, site.line, site.caller, site.callee_expr)
        preds = predicted_by_key.get(key, [])
        pred = preds[0] if preds else None
        pred_target = pred.target_symbol if pred else None
        pred_edge_type = pred.edge_type.value if pred else None
        pred_method = pred.resolution_method.value if (pred and pred.resolution_method) else None

        exp_has_target = site.expected_target is not None
        pred_has_target = pred is not None

        if site.expected_method is not None:
            method_support[site.expected_method] += 1
        if pred_method is not None:
            method_predicted[pred_method] += 1

        if not exp_has_target and not pred_has_target:
            outcome = "tn"
            overall_tn += 1
        elif not exp_has_target and pred_has_target:
            outcome = "fp"
            overall_fp += 1
            if pred_method is not None:
                method_fp[pred_method] += 1
        elif exp_has_target and not pred_has_target:
            outcome = "fn"
            overall_fn += 1
            if site.expected_method is not None:
                method_fn[site.expected_method] += 1
        else:
            exact_match = (
                pred_target == site.expected_target
                and pred_edge_type == site.expected_edge_type
                and pred_method == site.expected_method
            )
            if exact_match:
                outcome = "tp"
                overall_tp += 1
                if site.expected_method is not None:
                    method_tp[site.expected_method] += 1
            else:
                outcome = "mismatch"
                overall_fp += 1
                overall_fn += 1
                if pred_method is not None:
                    method_fp[pred_method] += 1
                if site.expected_method is not None:
                    method_fn[site.expected_method] += 1

        evaluations.append(
            SiteEvaluation(
                id=site.id,
                path=site.path,
                line=site.line,
                caller=site.caller,
                callee_expr=site.callee_expr,
                expected_target=site.expected_target,
                expected_edge_type=site.expected_edge_type,
                expected_method=site.expected_method,
                predicted_target=pred_target,
                predicted_edge_type=pred_edge_type,
                predicted_method=pred_method,
                outcome=outcome,
            )
        )

    per_method: list[MethodMetrics] = []
    for method in ALL_METHODS:
        tp = method_tp[method]
        fp = method_fp[method]
        fn = method_fn[method]
        prec = _ratio(tp, tp + fp)
        rec = _ratio(tp, tp + fn)
        per_method.append(
            MethodMetrics(
                method=method,
                support=method_support[method],
                predicted=method_predicted[method],
                tp=tp,
                fp=fp,
                fn=fn,
                precision=prec,
                recall=rec,
                f1=_f1(prec, rec),
            )
        )

    # Verify the core invariant: no CALLS edge exists without a non-textual resolver method.
    for edge in resolver.resolve_all():
        if edge.edge_type is EdgeType.CALLS and (
            edge.resolution_method is None or edge.resolution_method is ResolutionMethod.TEXTUAL
        ):
            raise AssertionError(f"CALLS edge missing resolver method: {edge}")

    report = BenchmarkReport(
        fixture_root=fixture_rel,
        labels_path=labels_path.relative_to(repo_root).as_posix()
        if labels_path.is_relative_to(repo_root)
        else labels_path.as_posix(),
        total_sites=len(sites),
        overall_tp=overall_tp,
        overall_fp=overall_fp,
        overall_fn=overall_fn,
        overall_tn=overall_tn,
        overall_precision=_ratio(overall_tp, overall_tp + overall_fp),
        overall_recall=_ratio(overall_tp, overall_tp + overall_fn),
        per_method=tuple(per_method),
        sites=tuple(evaluations),
    )

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(report.to_dict(), indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    return report


def format_report_table(report: BenchmarkReport) -> str:
    """Render a plain-text per-method precision/recall table."""
    lines = [
        f"Resolution benchmark: {report.labels_path} ({report.total_sites} labelled call sites)",
        "",
        f"{'Method':<14} {'Support':>7} {'Pred':>5} {'TP':>4} {'FP':>4} {'FN':>4} "
        f"{'Precision':>10} {'Recall':>8} {'F1':>8}",
        "-" * 72,
    ]
    for m in report.per_method:
        p = f"{m.precision:.4f}" if m.precision is not None else "n/a"
        r = f"{m.recall:.4f}" if m.recall is not None else "n/a"
        f1 = f"{m.f1:.4f}" if m.f1 is not None else "n/a"
        lines.append(
            f"{m.method:<14} {m.support:>7} {m.predicted:>5} {m.tp:>4} {m.fp:>4} {m.fn:>4} "
            f"{p:>10} {r:>8} {f1:>8}"
        )
    lines.append("-" * 72)
    op = f"{report.overall_precision:.4f}" if report.overall_precision is not None else "n/a"
    ore = f"{report.overall_recall:.4f}" if report.overall_recall is not None else "n/a"
    lines.append(
        f"Overall: TP={report.overall_tp} FP={report.overall_fp} FN={report.overall_fn} "
        f"TN={report.overall_tn} | Precision={op} Recall={ore}"
    )
    misses = [s for s in report.sites if s.outcome not in ("tp", "tn")]
    if misses:
        lines.append("")
        lines.append("Misses / mismatches:")
        for s in misses:
            lines.append(
                f"  {s.id} ({s.path}:{s.line} {s.callee_expr}): "
                f"expected=({s.expected_edge_type}, {s.expected_method}, {s.expected_target}) "
                f"got=({s.predicted_edge_type}, {s.predicted_method}, {s.predicted_target})"
            )
    return "\n".join(lines)

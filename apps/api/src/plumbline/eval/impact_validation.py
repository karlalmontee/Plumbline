"""Git-history-based validation of tiered impact analysis (spec §9, step 36).

Mines real commits from a repository's git history that modified a Python function/method
alongside other indexed files, treats the co-modified files in each commit as a noisy
approximate ground truth for "what had to move together", and evaluates each impact tier's
precision and recall without merging tiers.

Always records the caveat that git commits frequently bundle unrelated edits (tests, docs,
changelogs, or multi-feature changes), so history-based precision/recall is an approximate
proxy rather than clean hand-labelled ground truth.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn, Symbol, SymbolKind
from plumbline.db.store import Store
from plumbline.graph.builder import build_history_graph, build_revision_graph
from plumbline.graph.history import (
    DEFAULT_MAX_FILES_PER_COMMIT,
    _hardened_git_env,
    _normalize_git_path,
    compute_history_signals,
    persist_history_edges,
    read_bounded_history,
)
from plumbline.graph.impact import ImpactTier, analyze_impact
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot

IMPACT_VALIDATION_CAVEAT = (
    "Commits in git history frequently include unrelated edits (tests, documentation, "
    "changelog entries, or bundled refactors). Precision and recall against commit co-changes "
    "are therefore a noisy, approximate proxy rather than hand-labelled ground truth."
)

_COMMIT_HEADER = "__PLUMBLINE_DIFF_COMMIT__"
_DIFF_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True, slots=True)
class MinedFunctionCommit:
    """One historical commit that modified a Python function/method and companion files."""

    commit_sha: str
    target_path: str
    target_symbol: str
    changed_files: tuple[str, ...]
    ground_truth_files: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TierValidationMetrics:
    """Precision and recall metrics for a single impact tier over mined commits."""

    tier: str
    commits_evaluated: int
    commits_with_predictions: int
    true_positives: int
    predicted_total: int
    ground_truth_total: int
    micro_precision: float
    micro_recall: float
    macro_precision: float
    macro_recall: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "commits_evaluated": self.commits_evaluated,
            "commits_with_predictions": self.commits_with_predictions,
            "true_positives": self.true_positives,
            "predicted_total": self.predicted_total,
            "ground_truth_total": self.ground_truth_total,
            "micro_precision": round(self.micro_precision, 4),
            "micro_recall": round(self.micro_recall, 4),
            "macro_precision": round(self.macro_precision, 4),
            "macro_recall": round(self.macro_recall, 4),
        }


@dataclass(frozen=True, slots=True)
class ImpactValidationReport:
    """Full reproducible impact-validation report written to ``eval/results/impact.json``."""

    repo_name: str
    canonical_url: str
    commit_sha: str
    max_depth: int
    commits_scanned: int
    commits_evaluated: int
    cochange_training_commits: int
    temporal_split_mode: str
    caveat: str
    limitations: tuple[str, ...]
    per_tier: dict[str, TierValidationMetrics]
    all_structural_union: TierValidationMetrics
    sample_commits: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_name": self.repo_name,
            "canonical_url": self.canonical_url,
            "commit_sha": self.commit_sha,
            "max_depth": self.max_depth,
            "sample_counts": {
                "commits_scanned": self.commits_scanned,
                "commits_evaluated": self.commits_evaluated,
                "cochange_training_commits": self.cochange_training_commits,
                "temporal_split_mode": self.temporal_split_mode,
            },
            "caveat": self.caveat,
            "limitations": list(self.limitations),
            "per_tier": {k: v.to_dict() for k, v in self.per_tier.items()},
            "all_structural_union": self.all_structural_union.to_dict(),
            "sample_commits": list(self.sample_commits),
        }


def _read_unified_zero_diffs(
    repo_path: Path,
    *,
    ref: str,
    max_commits: int,
    timeout_seconds: float = 60.0,
    git_cmd: Sequence[str] = ("git",),
) -> str:
    """Read unified=0 diffs for up to ``max_commits`` non-merge commits."""
    scratch = Path(tempfile.mkdtemp(prefix="plumbline-impval-"))
    try:
        hooks_dir = scratch / "hooks"
        empty_home = scratch / "home"
        hooks_dir.mkdir()
        empty_home.mkdir()
        empty_cfg = scratch / "gitconfig"
        empty_cfg.write_text("", encoding="utf-8")

        cmd = [
            *git_cmd,
            "-c",
            f"core.hooksPath={hooks_dir.as_posix()}",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.quotepath=false",
            "-c",
            "gc.auto=0",
            "-c",
            "maintenance.auto=false",
            "log",
            "--no-merges",
            f"--max-count={max_commits}",
            "--no-renames",
            "-U0",
            f"--pretty=format:{_COMMIT_HEADER}%x1f%H",
            ref,
        ]
        proc = subprocess.run(  # noqa: S603 - hardened command list, no shell
            cmd,
            cwd=repo_path,
            env=_hardened_git_env(empty_home, empty_cfg),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"git log -U0 failed (exit {proc.returncode}): {proc.stderr[:240]}")
        return proc.stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def parse_commit_changed_lines(raw_diff: str) -> list[tuple[str, dict[str, list[tuple[int, int]]]]]:
    """Parse ``git log -U0`` output into ``[(commit_sha, {path: [(start, end), ...]})]``."""
    commits: list[tuple[str, dict[str, list[tuple[int, int]]]]] = []
    cur_sha: str | None = None
    cur_files: dict[str, list[tuple[int, int]]] = {}
    cur_path: str | None = None

    def _flush() -> None:
        if cur_sha is not None:
            commits.append((cur_sha, cur_files))

    for line in raw_diff.splitlines():
        if line.startswith(_COMMIT_HEADER + "\x1f"):
            _flush()
            cur_sha = line.split("\x1f", 1)[1].strip()
            cur_files = {}
            cur_path = None
            continue
        if cur_sha is None:
            continue
        file_match = _DIFF_FILE_RE.match(line)
        if file_match:
            cur_path = _normalize_git_path(file_match.group(1))
            cur_files.setdefault(cur_path, [])
            continue
        hunk_match = _HUNK_RE.match(line)
        if hunk_match and cur_path is not None:
            start = int(hunk_match.group(1))
            count = int(hunk_match.group(2)) if hunk_match.group(2) is not None else 1
            end = start + max(count, 1) - 1
            cur_files[cur_path].append((start, end))

    _flush()
    return commits


def mine_function_change_commits(
    repo_path: Path,
    *,
    ref: str,
    symbols_by_path: dict[str, list[Symbol]],
    indexed_paths: set[str],
    max_commits: int = 150,
    max_files_per_commit: int = DEFAULT_MAX_FILES_PER_COMMIT,
    max_samples: int = 50,
) -> tuple[int, list[MinedFunctionCommit]]:
    """Mine commits that changed a Python function/method and at least one companion file."""
    raw_diff = _read_unified_zero_diffs(repo_path, ref=ref, max_commits=max_commits)
    parsed = parse_commit_changed_lines(raw_diff)

    mined: list[MinedFunctionCommit] = []
    for sha, files_hunks in parsed:
        if len(files_hunks) < 2 or len(files_hunks) > max_files_per_commit:
            continue
        indexed_changed = sorted(p for p in files_hunks if p in indexed_paths)
        if len(indexed_changed) < 2:
            continue

        # Find the first indexed Python file in this commit whose modified hunk overlaps a
        # known function or method in the pinned revision.
        matched_target: tuple[str, str] | None = None
        for rel_path in indexed_changed:
            if not rel_path.endswith(".py"):
                continue
            fn_syms = [
                s
                for s in symbols_by_path.get(rel_path, ())
                if s.kind in (SymbolKind.FUNCTION, SymbolKind.METHOD)
            ]
            if not fn_syms:
                continue
            hunks = files_hunks.get(rel_path, ())
            for h_start, h_end in hunks:
                for sym in fn_syms:
                    if sym.start_line <= h_end and h_start <= sym.end_line:
                        matched_target = (rel_path, sym.qualified_name)
                        break
                if matched_target is not None:
                    break
            if matched_target is not None:
                break

        if matched_target is None:
            continue

        target_path, target_symbol = matched_target
        gt_files = tuple(p for p in indexed_changed if p != target_path)
        if not gt_files:
            continue
        mined.append(
            MinedFunctionCommit(
                commit_sha=sha,
                target_path=target_path,
                target_symbol=target_symbol,
                changed_files=tuple(indexed_changed),
                ground_truth_files=gt_files,
            )
        )
        if len(mined) >= max_samples:
            break

    return len(parsed), mined


def _compute_tier_metrics(
    tier_name: str,
    per_commit_sets: Sequence[tuple[set[str], set[str]]],
) -> TierValidationMetrics:
    n = len(per_commit_sets)
    if n == 0:
        return TierValidationMetrics(
            tier=tier_name,
            commits_evaluated=0,
            commits_with_predictions=0,
            true_positives=0,
            predicted_total=0,
            ground_truth_total=0,
            micro_precision=0.0,
            micro_recall=0.0,
            macro_precision=0.0,
            macro_recall=0.0,
        )

    tp_total = 0
    pred_total = 0
    gt_total = 0
    with_preds = 0
    prec_sum = 0.0
    rec_sum = 0.0

    for predicted, gt in per_commit_sets:
        tp = len(predicted & gt)
        tp_total += tp
        pred_total += len(predicted)
        gt_total += len(gt)
        if predicted:
            with_preds += 1
            prec_sum += tp / len(predicted)
        rec_sum += tp / len(gt) if gt else 0.0

    micro_p = tp_total / pred_total if pred_total > 0 else 0.0
    micro_r = tp_total / gt_total if gt_total > 0 else 0.0
    macro_p = prec_sum / with_preds if with_preds > 0 else 0.0
    macro_r = rec_sum / n
    return TierValidationMetrics(
        tier=tier_name,
        commits_evaluated=n,
        commits_with_predictions=with_preds,
        true_positives=tp_total,
        predicted_total=pred_total,
        ground_truth_total=gt_total,
        micro_precision=micro_p,
        micro_recall=micro_r,
        macro_precision=macro_p,
        macro_recall=macro_r,
    )


def validate_impact_against_history(
    repo_path: Path,
    *,
    repo_name: str,
    canonical_url: str,
    commit_sha: str,
    max_depth: int = 2,
    eval_commits: int = 150,
    cochange_history_commits: int = 400,
    min_cochange_support: int = 2,
    max_samples: int = 50,
    scan_limits: ScanLimits | None = None,
) -> ImpactValidationReport:
    """Index ``repo_path`` at ``commit_sha`` and validate impact tiers against git history."""
    conn = connect(":memory:")
    try:
        apply_migrations(conn)
        store = Store(conn)

        scan = scan_snapshot(repo_path, scan_limits or ScanLimits())
        registry = ParserRegistry([PythonTreeSitterParser()])
        parse_results, coverage = parse_snapshot(repo_path, scan.allowed, registry)

        repo_row = store.add_repository(
            RepositoryIn(canonical_url=canonical_url, display_name=repo_name)
        )
        rev = store.add_revision(
            RevisionIn(
                repository_id=repo_row.id,
                commit_sha=commit_sha,
                parser_version="0.7.0",
                config_hash=f"impact-val-d{max_depth}",
            )
        )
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
                for af in scan.allowed
            ],
        )
        edges = collect_revision_edges(parse_results)
        store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in parse_results})
        store.set_revision_parser_coverage(rev.id, coverage)
        persist_parsed_revision(store, rev.id, repo_path, scan.allowed, parse_results, edges)

        # Build co-change edges from strictly older commits when history is long enough
        # so the historical_co_change tier has zero temporal leakage from evaluated commits.
        all_history = read_bounded_history(
            repo_path,
            ref=commit_sha,
            max_commits=eval_commits + cochange_history_commits,
        )
        if len(all_history) > eval_commits:
            cochange_slice = all_history[eval_commits:]
            split_mode = "chronological_holdout_no_leakage"
        else:
            midpoint = max(1, len(all_history) // 2)
            cochange_slice = all_history[midpoint:]
            split_mode = "half_history_holdout"

        history_signals = compute_history_signals(
            cochange_slice,
            parse_results,
            max_commits=len(cochange_slice),
            min_support=min_cochange_support,
        )
        persist_history_edges(store, rev.id, history_signals.co_changes)

        s_graph = build_revision_graph(store, rev.id)
        h_graph = build_history_graph(store, rev.id)

        files_by_id = {f.id: f.path for f in store.list_files(rev.id) if f.skip_reason is None}
        indexed_paths = set(files_by_id.values())
        symbols_by_path: dict[str, list[Symbol]] = {}
        for sym in store.list_symbols(rev.id):
            fpath = files_by_id.get(sym.file_id)
            if fpath is not None:
                symbols_by_path.setdefault(fpath, []).append(sym)

        commits_scanned, mined = mine_function_change_commits(
            repo_path,
            ref=commit_sha,
            symbols_by_path=symbols_by_path,
            indexed_paths=indexed_paths,
            max_commits=eval_commits,
            max_samples=max_samples,
        )

        tier_pairs: dict[str, list[tuple[set[str], set[str]]]] = {
            tier.value: [] for tier in ImpactTier
        }
        union_pairs: list[tuple[set[str], set[str]]] = []
        sample_commits: list[dict[str, Any]] = []

        for mc in mined:
            gt = set(mc.ground_truth_files)
            report = analyze_impact(
                store,
                rev.id,
                qualified_name=mc.target_symbol,
                max_depth=max_depth,
                structural_graph=s_graph,
                history_graph=h_graph,
            )
            structural_union: set[str] = set()
            predicted_by_tier: dict[str, list[str]] = {}
            for tier in ImpactTier:
                pred = {
                    it.path
                    for it in report.tiers[tier].items
                    if it.path and it.path != mc.target_path
                }
                tier_pairs[tier.value].append((pred, gt))
                predicted_by_tier[tier.value] = sorted(pred)
                if tier is not ImpactTier.HISTORICAL_CO_CHANGE:
                    structural_union |= pred
            union_pairs.append((structural_union, gt))

            if len(sample_commits) < 15:
                sample_commits.append(
                    {
                        "commit_sha": mc.commit_sha,
                        "target_path": mc.target_path,
                        "target_symbol": mc.target_symbol,
                        "ground_truth_files": list(mc.ground_truth_files),
                        "predicted_by_tier": predicted_by_tier,
                    }
                )

        per_tier = {
            tier.value: _compute_tier_metrics(tier.value, tier_pairs[tier.value])
            for tier in ImpactTier
        }
        all_structural = _compute_tier_metrics("all_structural_union", union_pairs)

        limitations = (
            IMPACT_VALIDATION_CAVEAT,
            "Function-line matching maps historical diff hunks onto symbols at the pinned "
            f"HEAD commit ({commit_sha[:12]}), so older commits where line numbers shifted "
            "significantly may miss or mis-map the modified function.",
            "Dynamic dispatch, string-based decorators, and runtime plugin registrations are "
            "not visible to static AST/call resolution.",
            f"Co-change edges were trained on {len(cochange_slice)} strictly older commits "
            f"({split_mode}) to prevent temporal leakage from the evaluated commits.",
        )

        return ImpactValidationReport(
            repo_name=repo_name,
            canonical_url=canonical_url,
            commit_sha=commit_sha,
            max_depth=max_depth,
            commits_scanned=commits_scanned,
            commits_evaluated=len(mined),
            cochange_training_commits=len(cochange_slice),
            temporal_split_mode=split_mode,
            caveat=IMPACT_VALIDATION_CAVEAT,
            limitations=limitations,
            per_tier=per_tier,
            all_structural_union=all_structural,
            sample_commits=tuple(sample_commits),
        )
    finally:
        conn.close()


def format_impact_validation_markdown(report: ImpactValidationReport) -> str:
    """Render an ``ImpactValidationReport`` as Markdown with caveats next to the numbers."""
    lines = [
        f"# History-Based Impact Validation ({report.repo_name} @ `{report.commit_sha[:12]}`)",
        "",
        f"- **Commits scanned:** {report.commits_scanned}",
        f"- **Function-change commits evaluated:** {report.commits_evaluated}",
        f"- **Max traversal depth:** {report.max_depth}",
        f"- **Co-change training commits:** {report.cochange_training_commits} "
        f"(`{report.temporal_split_mode}`)",
        "",
        f"> **Caveat:** {report.caveat}",
        "",
        "| Tier | Commits w/ Preds | TP | Pred | GT | Micro P | Micro R | Macro P | Macro R |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for tier in ImpactTier:
        m = report.per_tier[tier.value]
        lines.append(
            f"| `{m.tier}` | {m.commits_with_predictions}/{m.commits_evaluated} "
            f"| {m.true_positives} | {m.predicted_total} | {m.ground_truth_total} "
            f"| {m.micro_precision:.4f} | {m.micro_recall:.4f} "
            f"| {m.macro_precision:.4f} | {m.macro_recall:.4f} |"
        )
    u = report.all_structural_union
    lines.append(
        f"| `{u.tier}` (summary only) | {u.commits_with_predictions}/{u.commits_evaluated} "
        f"| {u.true_positives} | {u.predicted_total} | {u.ground_truth_total} "
        f"| {u.micro_precision:.4f} | {u.micro_recall:.4f} "
        f"| {u.macro_precision:.4f} | {u.macro_recall:.4f} |"
    )
    lines.extend(["", "## Limitations", ""])
    for lim in report.limitations:
        lines.append(f"- {lim}")
    return "\n".join(lines) + "\n"


def write_impact_validation_outputs(
    report: ImpactValidationReport,
    output_dir: Path,
) -> tuple[Path, Path]:
    """Write ``impact.json`` and ``impact.md`` under ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "impact.json"
    md_path = output_dir / "impact.md"
    json_path.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
    md_path.write_text(format_impact_validation_markdown(report), encoding="utf-8")
    return json_path, md_path

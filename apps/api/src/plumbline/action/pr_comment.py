"""Deterministic, zero-LLM PR blast-radius and architectural diff comment generator (step 48)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import JobStatus, Repository, RepositoryIn
from plumbline.db.store import Store
from plumbline.graph import (
    ImpactReport,
    ImpactTier,
    RevisionDiff,
    analyze_impact,
    compute_revision_diff,
)
from plumbline.ingest.fetcher import SHA_RE, FetchLimits, Snapshot
from plumbline.ingest.pipeline import IndexConfig, IndexingService
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.security.secrets import redact

PR_COMMENT_MARKER = "<!-- plumbline-pr-blast-radius -->"
_MAX_FILES_IN_COMMENT = 20
_MAX_ITEMS_PER_TIER = 10

_TIER_ORDER: tuple[ImpactTier, ...] = (
    ImpactTier.DIRECT_REFERENCE,
    ImpactTier.IMPORT_DEPENDENCY,
    ImpactTier.TYPE_RELATION,
    ImpactTier.HEURISTIC_REFERENCE,
    ImpactTier.HISTORICAL_CO_CHANGE,
)


@dataclass(frozen=True, slots=True)
class FileImpactSummary:
    """Tiered impact summary for one changed file in the PR head revision."""

    path: str
    report: ImpactReport


@dataclass(frozen=True, slots=True)
class PRBlastRadiusReport:
    """Combined architectural diff and tiered blast radius for a PR."""

    base_sha: str
    head_sha: str
    depth: int
    changed_files: tuple[str, ...]
    diff: RevisionDiff
    file_impacts: tuple[FileImpactSummary, ...]
    aggregate_tier_counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_sha": self.base_sha,
            "head_sha": self.head_sha,
            "depth": self.depth,
            "changed_files": list(self.changed_files),
            "aggregate_tier_counts": dict(self.aggregate_tier_counts),
            "diff": {
                "added_modules": list(self.diff.added_modules),
                "removed_modules": list(self.diff.removed_modules),
                "added_edge_count": len(self.diff.added_edges),
                "removed_edge_count": len(self.diff.removed_edges),
                "edge_deltas_by_type": [
                    {
                        "edge_type": d.edge_type,
                        "added": d.added,
                        "removed": d.removed,
                        "net": d.net,
                    }
                    for d in self.diff.edge_deltas_by_type
                ],
                "new_cycles": [list(c.shortest_cycle) for c in self.diff.new_cycles],
                "resolved_cycles": [list(c.shortest_cycle) for c in self.diff.resolved_cycles],
                "coupling_shifts": [
                    {
                        "module_name": s.module_name,
                        "path": s.path,
                        "delta_fan_in": s.delta_fan_in,
                        "delta_fan_out": s.delta_fan_out,
                        "base_instability": s.base_instability,
                        "head_instability": s.head_instability,
                    }
                    for s in self.diff.coupling_shifts
                ],
                "added_entry_points": [ep.qualified_name for ep in self.diff.added_entry_points],
                "removed_entry_points": [
                    ep.qualified_name for ep in self.diff.removed_entry_points
                ],
            },
            "file_impacts": [
                {
                    "path": fi.path,
                    "tier_counts": fi.report.tier_counts(),
                }
                for fi in self.file_impacts
            ],
        }


def _snapshot_digest_sha(directory: Path, explicit_sha: str | None) -> str:
    if explicit_sha is not None:
        cleaned = explicit_sha.strip().lower()
        if SHA_RE.fullmatch(cleaned):
            return cleaned
    report = scan_snapshot(directory, ScanLimits())
    digest = hashlib.sha1(usedforsecurity=False)
    for item in sorted(report.allowed, key=lambda f: f.path):
        digest.update(item.path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(item.content_hash.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _index_local_dir(store: Store, repo: Repository, directory: Path, commit_sha: str) -> int:
    resolved = directory.resolve()

    def _resolve_ref(_repo: Repository, _ref: str, _limits: FetchLimits) -> str:
        return commit_sha

    @contextmanager
    def _fetch_dir(_repo: Repository, sha: str, _limits: FetchLimits) -> Iterator[Snapshot]:
        yield Snapshot(path=resolved, commit_sha=sha, ref=sha, remote=str(resolved))

    indexer = IndexingService(
        store,
        config=IndexConfig(),
        resolve_ref=_resolve_ref,
        fetch_repo=_fetch_dir,
    )
    start = indexer.start_index(repo.id, ref=commit_sha)
    indexer.shutdown(wait=True)
    job = store.get_job(start.job.id)
    if job.status is JobStatus.FAILED:
        raise RuntimeError(f"Indexing {resolved} failed: {job.error or 'unknown error'}")
    return start.revision.id


def analyze_pr_blast_radius(
    base_dir: Path,
    head_dir: Path,
    *,
    base_sha: str | None = None,
    head_sha: str | None = None,
    changed_files: Sequence[str] | None = None,
    depth: int = 2,
) -> PRBlastRadiusReport:
    """Index base and head snapshots in memory and compute diff + tiered PR blast radius."""
    if not base_dir.is_dir():
        raise FileNotFoundError(f"Base directory not found: {base_dir}")
    if not head_dir.is_dir():
        raise FileNotFoundError(f"Head directory not found: {head_dir}")

    clamped_depth = max(1, min(depth, 6))
    pinned_base = _snapshot_digest_sha(base_dir, base_sha)
    pinned_head = _snapshot_digest_sha(head_dir, head_sha)
    if pinned_head == pinned_base and head_sha is None:
        # Ensure distinct revision rows when comparing identical trees in dry-run tests.
        pinned_head = hashlib.sha1(
            f"head:{pinned_head}".encode(), usedforsecurity=False
        ).hexdigest()

    conn = connect(":memory:")
    try:
        apply_migrations(conn)
        store = Store(conn)
        repo = store.add_repository(
            RepositoryIn(
                provider="github",
                canonical_url="https://github.com/local/pr-blast-radius",
                display_name="local/pr-blast-radius",
            )
        )
        base_rev_id = _index_local_dir(store, repo, base_dir, pinned_base)
        head_rev_id = _index_local_dir(store, repo, head_dir, pinned_head)

        diff = compute_revision_diff(store, base_rev_id, head_rev_id)

        base_files = {
            f.path: f.content_hash for f in store.list_files(base_rev_id) if f.skip_reason is None
        }
        head_files = {
            f.path: f.content_hash for f in store.list_files(head_rev_id) if f.skip_reason is None
        }

        if changed_files is not None:
            normalized = sorted({p.strip().replace("\\", "/") for p in changed_files if p.strip()})
            effective_changed = [p for p in normalized if p in head_files]
        else:
            effective_changed = sorted(
                path for path, chash in head_files.items() if base_files.get(path) != chash
            )

        file_impacts: list[FileImpactSummary] = []
        agg_counts: dict[str, int] = {tier.value: 0 for tier in _TIER_ORDER}

        for rel_path in effective_changed[:_MAX_FILES_IN_COMMENT]:
            impact_report = analyze_impact(
                store,
                head_rev_id,
                file_path=rel_path,
                max_depth=clamped_depth,
            )
            file_impacts.append(FileImpactSummary(path=rel_path, report=impact_report))
            counts = impact_report.tier_counts()
            for tier in _TIER_ORDER:
                agg_counts[tier.value] += counts.get(tier.value, 0)

        return PRBlastRadiusReport(
            base_sha=pinned_base,
            head_sha=pinned_head,
            depth=clamped_depth,
            changed_files=tuple(effective_changed),
            diff=diff,
            file_impacts=tuple(file_impacts),
            aggregate_tier_counts=agg_counts,
        )
    finally:
        conn.close()


def render_pr_comment_markdown(report: PRBlastRadiusReport) -> str:
    """Render a concise, deterministic GitHub PR comment with diff and 5-tier blast radius."""
    lines: list[str] = [
        PR_COMMENT_MARKER,
        "## Plumbline PR Blast Radius & Architectural Diff",
        "",
        f"Base `{report.base_sha[:12]}` -> Head `{report.head_sha[:12]}` "
        f"(traversal depth `{report.depth}`, deterministic zero-LLM analysis)",
        "",
        "### Summary",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Indexed changed files | {len(report.changed_files)} |",
        (
            f"| Modules added / removed | "
            f"+{len(report.diff.added_modules)} / -{len(report.diff.removed_modules)} |"
        ),
        (
            f"| Structural edges added / removed | "
            f"+{len(report.diff.added_edges)} / -{len(report.diff.removed_edges)} |"
        ),
        (
            f"| New / resolved import cycles | "
            f"+{len(report.diff.new_cycles)} / -{len(report.diff.resolved_cycles)} |"
        ),
        "",
        "### Tiered Blast Radius (Aggregate)",
        "",
        "| Tier | Affected Items |",
        "| --- | --- |",
    ]

    tier_labels = {
        ImpactTier.DIRECT_REFERENCE: "Direct Reference (CALLS / REFERENCES / ROUTES_TO)",
        ImpactTier.IMPORT_DEPENDENCY: "Import Dependency (IMPORTS)",
        ImpactTier.TYPE_RELATION: "Type Relation (EXTENDS)",
        ImpactTier.HEURISTIC_REFERENCE: "Heuristic Reference (textual / low-confidence)",
        ImpactTier.HISTORICAL_CO_CHANGE: "Historical Co-Change (git history, non-structural)",
    }
    for tier in _TIER_ORDER:
        lines.append(f"| {tier_labels[tier]} | {report.aggregate_tier_counts.get(tier.value, 0)} |")

    lines.extend(
        [
            "",
            "> **Note:** Static analysis cannot guarantee completeness for dynamic dispatch, "
            "reflection, monkey-patching, or runtime plugins.",
            "",
        ]
    )

    if report.diff.new_cycles:
        lines.append("### New Import Cycles Introduced")
        lines.append("")
        for cycle in report.diff.new_cycles:
            lines.append(f"- `{' -> '.join(cycle.shortest_cycle)}`")
        lines.append("")

    if report.diff.resolved_cycles:
        lines.append("### Resolved Import Cycles")
        lines.append("")
        for cycle in report.diff.resolved_cycles:
            lines.append(f"- `{' -> '.join(cycle.shortest_cycle)}`")
        lines.append("")

    if report.diff.added_modules or report.diff.removed_modules or report.diff.edge_deltas_by_type:
        lines.append("### Architectural Diff")
        lines.append("")
        if report.diff.added_modules:
            lines.append(
                "- **Added modules:** "
                + ", ".join(f"`{m}`" for m in report.diff.added_modules[:15])
            )
        if report.diff.removed_modules:
            lines.append(
                "- **Removed modules:** "
                + ", ".join(f"`{m}`" for m in report.diff.removed_modules[:15])
            )
        if report.diff.edge_deltas_by_type:
            deltas = ", ".join(
                f"`{d.edge_type}` (+{d.added}/-{d.removed}, net {d.net:+d})"
                for d in report.diff.edge_deltas_by_type
            )
            lines.append(f"- **Edge deltas:** {deltas}")
        if report.diff.coupling_shifts:
            top_shifts = ", ".join(
                f"`{s.module_name}` (in {s.delta_fan_in:+d}, out {s.delta_fan_out:+d}, "
                f"I {s.base_instability:.2f}->{s.head_instability:.2f})"
                for s in report.diff.coupling_shifts[:5]
            )
            lines.append(f"- **Top coupling shifts:** {top_shifts}")
        lines.append("")

    if report.file_impacts:
        lines.append("<details>")
        lines.append(
            f"<summary>Per-file tiered blast radius ({len(report.file_impacts)} files)</summary>"
        )
        lines.append("")
        for fi in report.file_impacts:
            lines.append(f"#### `{fi.path}`")
            any_items = False
            for tier in _TIER_ORDER:
                bucket = fi.report.tiers[tier]
                if not bucket.items:
                    continue
                any_items = True
                lines.append(f"- **{bucket.label}** ({len(bucket.items)}):")
                for item in bucket.items[:_MAX_ITEMS_PER_TIER]:
                    lines.append(
                        f"  - `d={item.depth}` `{item.symbol}` (`{item.path}`, "
                        f"`{item.edge_type.value}/{item.origin.value}`)"
                    )
            if not any_items:
                lines.append("- No downstream dependents detected within configured depth.")
            lines.append("")
        lines.append("</details>")
        lines.append("")

    return redact("\n".join(lines).rstrip() + "\n")

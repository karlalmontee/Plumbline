"""Typer CLI entrypoint for ``repopilot`` / ``plumbline`` (steps 23, 26, 33, 42, 46)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

import click
import typer

from plumbline.action import analyze_pr_blast_radius, render_pr_comment_markdown
from plumbline.agent import InvestigatorAgent, InvestigatorConfig, InvestigatorToolbox
from plumbline.api.routes_ask import normalize_question
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    JobStatus,
    Repository,
    RepositoryIn,
    Revision,
)
from plumbline.db.store import NotFoundError, Store
from plumbline.demo.export import export_demo_bundle
from plumbline.eval.answers import (
    ProviderMode,
    build_offline_mock_provider,
    format_answer_eval_markdown,
    run_answer_eval_from_paths,
)
from plumbline.eval.impact_validation import (
    format_impact_validation_markdown,
    validate_impact_against_history,
    write_impact_validation_outputs,
)
from plumbline.eval.runner import (
    VALID_CONFIGS,
    EmbedderMode,
    EvalConfigName,
    format_ablation_markdown,
    format_eval_markdown,
    run_ablation_suite,
    run_eval_from_paths,
)
from plumbline.eval.schema import EvalSplit
from plumbline.graph import (
    ImpactTier,
    analyze_impact,
    build_revision_graph,
    build_revision_overview,
    compute_architecture_health,
    compute_revision_diff,
)
from plumbline.ingest.fetcher import SHA_RE, FetchError, FetchLimits, Snapshot
from plumbline.ingest.pipeline import IndexConfig, IndexingService
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.llm import (
    GeminiLLMProvider,
    InvalidModelOutputError,
    LLMProvider,
    LLMProviderError,
)
from plumbline.mcp import MCPServerConfig, run_stdio_server
from plumbline.search import ChunkSpec, HybridConfig, HybridRetriever, LexicalIndex
from plumbline.security.secrets import install_secret_log_filter, redact
from plumbline.security.url_validator import URLValidationError, validate_repo_url
from plumbline.verifier import ClaimVerifier

DEFAULT_DB_PATH = Path(".plumbline") / "plumbline.db"
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")

app = typer.Typer(
    name="repopilot",
    help="Plumbline / RepoPilot CLI: codebase answers you can verify.",
    no_args_is_help=True,
    add_completion=False,
)


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _resolve_db_path(db: Path | None) -> Path:
    if db is not None:
        return db
    env_db = os.environ.get("PLUMBLINE_DB")
    if env_db:
        return Path(env_db)
    return DEFAULT_DB_PATH


@contextmanager
def _open_store(db_path: Path) -> Iterator[Store]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        apply_migrations(conn)
        yield Store(conn)
    finally:
        conn.close()


def _resolve_revision(store: Store, revision_id: int | None) -> Revision:
    if revision_id is not None:
        try:
            return store.get_revision(revision_id)
        except NotFoundError as exc:
            typer.echo(f"Error: revision {revision_id} not found.", err=True)
            raise typer.Exit(code=1) from exc

    row = store.conn.execute(
        "SELECT id FROM revisions WHERE status = 'ready' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        typer.echo(
            "Error: no indexed ready revision found in database. "
            "Run 'repopilot index <target>' first.",
            err=True,
        )
        raise typer.Exit(code=1)
    return store.get_revision(int(row["id"]))


def _compute_local_snapshot_sha(local_dir: Path, explicit_sha: str | None) -> str:
    if explicit_sha is not None:
        sha = explicit_sha.strip().lower()
        if not SHA_RE.fullmatch(sha):
            typer.echo("Error: --commit-sha must be a 40-character lowercase hex SHA.", err=True)
            raise typer.Exit(code=2)
        return sha

    if (local_dir / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-c", "core.hooksPath=", "rev-parse", "HEAD"],  # noqa: S607
                cwd=local_dir,
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            candidate = proc.stdout.strip().lower()
            if SHA_RE.fullmatch(candidate):
                return candidate
        except (OSError, subprocess.SubprocessError):
            pass

    report = scan_snapshot(local_dir, ScanLimits())
    digest = hashlib.sha1(usedforsecurity=False)
    for item in sorted(report.allowed, key=lambda f: f.path):
        digest.update(item.path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(item.content_hash.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _build_chunks_from_store(store: Store, revision_id: int) -> list[ChunkSpec]:
    files_by_id = {f.id: f.path for f in store.list_files(revision_id) if f.skip_reason is None}
    syms_by_id = {s.id: s for s in store.list_symbols(revision_id)}
    out: list[ChunkSpec] = []
    for chunk in store.list_chunks(revision_id):
        path = files_by_id.get(chunk.file_id)
        if path is None:
            continue
        sym = syms_by_id.get(chunk.symbol_id) if chunk.symbol_id is not None else None
        out.append(
            ChunkSpec(
                path=path,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                header=chunk.header,
                text=chunk.text,
                chunk_hash=chunk.chunk_hash,
                symbol_name=sym.name if sym is not None else None,
                qualified_name=sym.qualified_name if sym is not None else None,
                symbol_kind=sym.kind if sym is not None else None,
                signature=sym.signature if sym is not None else None,
                docstring=sym.docstring if sym is not None else None,
            )
        )
    return out


# ---------------------------------------------------------------------------- Core CLI commands


@app.command("index")
def cmd_index(
    target: Annotated[
        str,
        typer.Argument(help="Public GitHub repository URL or local directory path to index."),
    ],
    ref: Annotated[
        str | None,
        typer.Option("--ref", help="Git branch, tag, or commit SHA (for remote URLs)."),
    ] = None,
    commit_sha: Annotated[
        str | None,
        typer.Option(
            "--commit-sha",
            help="Explicit 40-hex commit SHA override when indexing a local directory.",
        ),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite database (default: .plumbline/plumbline.db)."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit structured JSON output."),
    ] = False,
) -> None:
    """Index a GitHub repository URL or local directory into the local SQLite store."""
    install_secret_log_filter()
    db_path = _resolve_db_path(db)
    local_path = Path(target)
    is_local = local_path.is_dir()

    with _open_store(db_path) as store:
        if is_local:
            resolved_dir = local_path.resolve()
            slug = _SAFE_SLUG_RE.sub("-", resolved_dir.name).strip("-") or "local-repo"
            canonical_url = f"https://github.com/local/{slug}"
            display_name = f"local/{slug}"
            pinned_sha = _compute_local_snapshot_sha(resolved_dir, commit_sha)

            existing_repo = store.find_repository_by_url(canonical_url)
            repo = (
                existing_repo
                if existing_repo is not None
                else store.add_repository(
                    RepositoryIn(
                        provider="github",
                        canonical_url=canonical_url,
                        display_name=display_name,
                    )
                )
            )

            def _resolve_local_ref(_repo: Repository, _ref: str, _limits: FetchLimits) -> str:
                return pinned_sha

            @contextmanager
            def _fetch_local_dir(
                _repo: Repository, sha: str, _limits: FetchLimits
            ) -> Iterator[Snapshot]:
                yield Snapshot(
                    path=resolved_dir,
                    commit_sha=sha,
                    ref=ref or "local",
                    remote=str(resolved_dir),
                )

            indexer = IndexingService(
                store,
                config=IndexConfig(),
                resolve_ref=_resolve_local_ref,
                fetch_repo=_fetch_local_dir,
            )
        else:
            try:
                canonical = validate_repo_url(target)
            except URLValidationError as exc:
                typer.echo(
                    f"Error: invalid repository URL ({exc.reason.value}): {exc.message}", err=True
                )
                raise typer.Exit(code=2) from exc

            existing_repo = store.find_repository_by_url(canonical.url)
            repo = (
                existing_repo
                if existing_repo is not None
                else store.add_repository(
                    RepositoryIn(
                        provider="github",
                        canonical_url=canonical.url,
                        display_name=canonical.display_name,
                    )
                )
            )
            indexer = IndexingService(store, config=IndexConfig())

        try:
            start = indexer.start_index(repo.id, ref=ref)
        except (FetchError, URLValidationError) as exc:
            indexer.shutdown(wait=True)
            typer.echo(f"Error: {redact(str(exc))}", err=True)
            raise typer.Exit(code=1) from exc

        indexer.shutdown(wait=True)
        job = store.get_job(start.job.id)
        rev = store.get_revision(start.revision.id)

        if job.status is JobStatus.FAILED:
            typer.echo(f"Error: indexing failed: {job.error or 'unknown error'}", err=True)
            raise typer.Exit(code=1)

        overview = build_revision_overview(store, rev.id)
        payload = {
            "db": str(db_path),
            "repository_id": repo.id,
            "display_name": repo.display_name,
            "canonical_url": repo.canonical_url,
            "revision_id": rev.id,
            "commit_sha": rev.commit_sha,
            "status": rev.status.value,
            "reused": start.reused,
            "file_count": overview.file_count,
            "symbol_count": overview.symbol_count,
            "edge_count": overview.edge_count,
            "languages": overview.languages,
            "warnings": job.warnings,
        }

        if json_output:
            typer.echo(json.dumps(payload, indent=2))
            return

        reused_note = " (reused)" if start.reused else ""
        typer.echo(f"Indexed {repo.display_name} @ {rev.commit_sha[:12]}{reused_note}")
        typer.echo(f"  revision_id : {rev.id}")
        typer.echo(f"  commit_sha  : {rev.commit_sha}")
        typer.echo(f"  status      : {rev.status.value}")
        typer.echo(
            f"  counts      : {overview.file_count} files, "
            f"{overview.symbol_count} symbols, {overview.edge_count} edges"
        )
        if overview.languages:
            langs = ", ".join(f"{k}={v}" for k, v in sorted(overview.languages.items()))
            typer.echo(f"  languages   : {langs}")
        if job.warnings:
            typer.echo(f"  warnings    : {len(job.warnings)}")
            for warning in job.warnings:
                typer.echo(f"    - {warning}")
        typer.echo(f"  db          : {db_path}")


@app.command("health")
def cmd_health(
    revision: Annotated[
        int | None,
        typer.Option("--revision", "-r", help="Revision ID (defaults to latest ready revision)."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite database (default: .plumbline/plumbline.db)."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit structured JSON output."),
    ] = False,
) -> None:
    """Inspect architecture health: cycles, coupling/instability, SDP flags, and entry points."""
    db_path = _resolve_db_path(db)
    with _open_store(db_path) as store:
        rev = _resolve_revision(store, revision)
        health = compute_architecture_health(store, rev.id)
        overview = build_revision_overview(store, rev.id)

        payload = {
            "revision_id": rev.id,
            "commit_sha": rev.commit_sha,
            "file_count": overview.file_count,
            "symbol_count": overview.symbol_count,
            "edge_count": overview.edge_count,
            "module_count": len(health.modules),
            "cycle_count": len(health.cycles),
            "cycles": [
                {
                    "members": list(c.members),
                    "shortest_cycle": list(c.shortest_cycle),
                }
                for c in health.cycles
            ],
            "modules": [
                {
                    "module_name": m.module_name,
                    "path": m.path,
                    "package": m.package,
                    "fan_in": m.fan_in,
                    "fan_out": m.fan_out,
                    "instability": m.instability,
                }
                for m in health.modules
            ],
            "stability_violations": [
                {
                    "source_module": v.source_module,
                    "target_module": v.target_module,
                    "source_instability": v.source_instability,
                    "target_instability": v.target_instability,
                }
                for v in health.stability_violations
            ],
            "entry_points": [
                {
                    "kind": ep.kind,
                    "module_name": ep.module_name,
                    "path": ep.path,
                    "qualified_name": ep.qualified_name,
                    "start_line": ep.start_line,
                    "end_line": ep.end_line,
                    "reason": ep.reason,
                }
                for ep in health.entry_points
            ],
        }

        if json_output:
            typer.echo(json.dumps(payload, indent=2))
            return

        typer.echo(f"Architecture Health — revision {rev.id} ({rev.commit_sha[:12]})")
        typer.echo(
            f"  modules={len(health.modules)}  files={overview.file_count}  "
            f"symbols={overview.symbol_count}  edges={overview.edge_count}  "
            f"cycles={len(health.cycles)}  sdp_flags={len(health.stability_violations)}"
        )

        if health.cycles:
            typer.echo("\nImport Cycles:")
            for cycle in health.cycles:
                typer.echo("  - " + " -> ".join(cycle.shortest_cycle))
        else:
            typer.echo("\nImport Cycles: none")

        if health.modules:
            typer.echo("\nModule Coupling (fan-in / fan-out / instability):")
            top_modules = sorted(
                health.modules,
                key=lambda m: (-(m.fan_in + m.fan_out), m.module_name),
            )[:15]
            for m in top_modules:
                typer.echo(
                    f"  - {m.module_name} ({m.path}): "
                    f"in={m.fan_in} out={m.fan_out} I={m.instability:.2f}"
                )

        if health.stability_violations:
            typer.echo("\nStability Violations (SDP):")
            for v in health.stability_violations:
                typer.echo(
                    f"  - {v.source_module} (I={v.source_instability:.2f}) -> "
                    f"{v.target_module} (I={v.target_instability:.2f})"
                )

        if health.entry_points:
            typer.echo("\nEntry Points:")
            for ep in health.entry_points[:15]:
                typer.echo(
                    f"  - [{ep.kind}] {ep.qualified_name} ({ep.path}:{ep.start_line}-{ep.end_line})"
                )


@app.command("impact")
def cmd_impact(
    symbol: Annotated[
        str | None,
        typer.Option("--symbol", "-s", help="Qualified symbol name to analyze."),
    ] = None,
    symbol_id: Annotated[
        int | None,
        typer.Option("--symbol-id", help="Numeric symbol ID to analyze."),
    ] = None,
    path: Annotated[
        str | None,
        typer.Option("--path", "-p", help="Relative file path to analyze."),
    ] = None,
    depth: Annotated[
        int,
        typer.Option("--depth", "-d", min=1, max=6, help="Traversal depth (1..6)."),
    ] = 2,
    revision: Annotated[
        int | None,
        typer.Option("--revision", "-r", help="Revision ID (defaults to latest ready revision)."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite database (default: .plumbline/plumbline.db)."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit structured JSON output."),
    ] = False,
) -> None:
    """Run tiered change-impact analysis for a symbol or file."""
    if symbol is None and symbol_id is None and path is None:
        typer.echo("Error: provide at least one of --symbol, --symbol-id, or --path.", err=True)
        raise typer.Exit(code=2)

    db_path = _resolve_db_path(db)
    with _open_store(db_path) as store:
        rev = _resolve_revision(store, revision)
        try:
            report = analyze_impact(
                store,
                rev.id,
                symbol_id=symbol_id,
                qualified_name=symbol,
                file_path=path,
                max_depth=depth,
            )
        except (NotFoundError, ValueError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

        tier_order = (
            ImpactTier.DIRECT_REFERENCE,
            ImpactTier.IMPORT_DEPENDENCY,
            ImpactTier.TYPE_RELATION,
            ImpactTier.HEURISTIC_REFERENCE,
            ImpactTier.HISTORICAL_CO_CHANGE,
        )
        payload = {
            "revision_id": report.revision_id,
            "commit_sha": report.commit_sha,
            "target_type": report.target_type,
            "target": report.target,
            "max_depth": report.max_depth,
            "cycles_encountered": report.cycles_encountered,
            "tier_counts": report.tier_counts(),
            "tiers": {
                tier.value: {
                    "label": report.tiers[tier].label,
                    "description": report.tiers[tier].description,
                    "items": [
                        {
                            "depth": item.depth,
                            "path": item.path,
                            "symbol": item.symbol,
                            "symbol_id": item.symbol_id,
                            "edge_type": item.edge_type.value,
                            "origin": item.origin.value,
                            "resolution_method": (
                                item.resolution_method.value
                                if item.resolution_method is not None
                                else None
                            ),
                            "confidence": item.confidence,
                            "via_symbol": item.via_symbol,
                            "evidence_path": item.evidence_path,
                            "evidence_start": item.evidence_start,
                            "evidence_end": item.evidence_end,
                            "note": item.note,
                        }
                        for item in report.tiers[tier].items
                    ],
                }
                for tier in tier_order
            },
        }

        if json_output:
            typer.echo(json.dumps(payload, indent=2))
            return

        typer.echo(
            f"Impact Analysis — {report.target_type} {report.target} "
            f"(revision {report.revision_id}, depth={report.max_depth})"
        )
        typer.echo(
            "Note: Static analysis cannot guarantee completeness for dynamic dispatch, "
            "reflection, or runtime plugins."
        )
        for tier in tier_order:
            bucket = report.tiers[tier]
            typer.echo(f"\n[{bucket.label}] ({len(bucket.items)}) — {bucket.description}")
            if not bucket.items:
                typer.echo("  (none)")
                continue
            for item in bucket.items:
                loc = (
                    f"{item.evidence_path}:{item.evidence_start}-{item.evidence_end}"
                    if item.evidence_path and item.evidence_start and item.evidence_end
                    else item.path
                )
                typer.echo(
                    f"  - d={item.depth} {item.symbol} ({loc}) "
                    f"[{item.edge_type.value}/{item.origin.value} conf={item.confidence:.2f}]"
                )


@app.command("diff")
def cmd_diff(
    base: Annotated[
        int,
        typer.Option("--base", "-b", min=1, help="Base indexed revision ID."),
    ],
    head: Annotated[
        int,
        typer.Option("--head", min=1, help="Head indexed revision ID."),
    ],
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite database (default: .plumbline/plumbline.db)."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit structured JSON output."),
    ] = False,
) -> None:
    """Compute a deterministic architectural diff between two indexed revisions."""
    db_path = _resolve_db_path(db)
    with _open_store(db_path) as store:
        try:
            diff = compute_revision_diff(store, base, head)
        except NotFoundError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc

        payload = {
            "base_revision_id": diff.base_revision_id,
            "head_revision_id": diff.head_revision_id,
            "base_commit_sha": diff.base_commit_sha,
            "head_commit_sha": diff.head_commit_sha,
            "added_modules": list(diff.added_modules),
            "removed_modules": list(diff.removed_modules),
            "added_edge_count": len(diff.added_edges),
            "removed_edge_count": len(diff.removed_edges),
            "edge_deltas_by_type": [
                {
                    "edge_type": d.edge_type,
                    "added": d.added,
                    "removed": d.removed,
                    "net": d.net,
                }
                for d in diff.edge_deltas_by_type
            ],
            "new_cycles": [
                {"members": list(c.members), "shortest_cycle": list(c.shortest_cycle)}
                for c in diff.new_cycles
            ],
            "resolved_cycles": [
                {"members": list(c.members), "shortest_cycle": list(c.shortest_cycle)}
                for c in diff.resolved_cycles
            ],
            "coupling_shifts": [
                {
                    "module_name": s.module_name,
                    "path": s.path,
                    "base_fan_in": s.base_fan_in,
                    "head_fan_in": s.head_fan_in,
                    "delta_fan_in": s.delta_fan_in,
                    "base_fan_out": s.base_fan_out,
                    "head_fan_out": s.head_fan_out,
                    "delta_fan_out": s.delta_fan_out,
                    "base_instability": s.base_instability,
                    "head_instability": s.head_instability,
                    "delta_instability": s.delta_instability,
                }
                for s in diff.coupling_shifts
            ],
            "added_entry_points": [
                {
                    "kind": ep.kind,
                    "qualified_name": ep.qualified_name,
                    "path": ep.path,
                    "start_line": ep.start_line,
                    "end_line": ep.end_line,
                }
                for ep in diff.added_entry_points
            ],
            "removed_entry_points": [
                {
                    "kind": ep.kind,
                    "qualified_name": ep.qualified_name,
                    "path": ep.path,
                    "start_line": ep.start_line,
                    "end_line": ep.end_line,
                }
                for ep in diff.removed_entry_points
            ],
        }

        if json_output:
            typer.echo(json.dumps(payload, indent=2))
            return

        typer.echo(
            f"Architectural Diff — rev {diff.base_revision_id} ({diff.base_commit_sha[:12]}) "
            f"-> rev {diff.head_revision_id} ({diff.head_commit_sha[:12]})"
        )
        typer.echo(
            f"  modules: +{len(diff.added_modules)} / -{len(diff.removed_modules)}  |  "
            f"edges: +{len(diff.added_edges)} / -{len(diff.removed_edges)}  |  "
            f"cycles: +{len(diff.new_cycles)} / -{len(diff.resolved_cycles)}"
        )

        if diff.added_modules:
            typer.echo("\nAdded Modules:")
            for mod in diff.added_modules:
                typer.echo(f"  + {mod}")
        if diff.removed_modules:
            typer.echo("\nRemoved Modules:")
            for mod in diff.removed_modules:
                typer.echo(f"  - {mod}")
        if diff.edge_deltas_by_type:
            typer.echo("\nEdge Deltas by Type:")
            for d in diff.edge_deltas_by_type:
                typer.echo(f"  - {d.edge_type}: +{d.added} / -{d.removed} (net {d.net:+d})")
        if diff.new_cycles:
            typer.echo("\nNew Cycles:")
            for c in diff.new_cycles:
                typer.echo("  + " + " -> ".join(c.shortest_cycle))
        if diff.resolved_cycles:
            typer.echo("\nResolved Cycles:")
            for c in diff.resolved_cycles:
                typer.echo("  - " + " -> ".join(c.shortest_cycle))
        if diff.coupling_shifts:
            typer.echo("\nCoupling Shifts:")
            for s in diff.coupling_shifts[:15]:
                typer.echo(
                    f"  - {s.module_name}: in {s.base_fan_in}->{s.head_fan_in} "
                    f"({s.delta_fan_in:+d}), out {s.base_fan_out}->{s.head_fan_out} "
                    f"({s.delta_fan_out:+d}), I {s.base_instability:.2f}->{s.head_instability:.2f}"
                )


@app.command("ask")
def cmd_ask(
    question: Annotated[
        str,
        typer.Argument(help="Natural-language architecture question to investigate."),
    ],
    revision: Annotated[
        int | None,
        typer.Option("--revision", "-r", help="Revision ID (defaults to latest ready revision)."),
    ] = None,
    provider: Annotated[
        str,
        typer.Option(
            "--provider",
            help="LLM provider: auto (Gemini if GEMINI_API_KEY is set), gemini, or mock.",
        ),
    ] = "auto",
    model: Annotated[
        str | None,
        typer.Option("--model", help="Optional LLM model override (e.g. gemini-2.5-flash)."),
    ] = None,
    snapshot: Annotated[
        Path | None,
        typer.Option(
            "--snapshot",
            help="Optional local snapshot directory for exact source-line verification.",
        ),
    ] = None,
    no_cache: Annotated[
        bool,
        typer.Option("--no-cache", help="Bypass the SQLite answer cache."),
    ] = False,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite database (default: .plumbline/plumbline.db)."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit structured JSON output."),
    ] = False,
) -> None:
    """Ask a question about an indexed revision using the investigator agent and verifier."""
    install_secret_log_filter()
    if provider not in ("auto", "gemini", "mock"):
        typer.echo("Error: --provider must be one of: auto, gemini, mock.", err=True)
        raise typer.Exit(code=2)

    db_path = _resolve_db_path(db)
    with _open_store(db_path) as store:
        rev = _resolve_revision(store, revision)

        llm_provider: LLMProvider
        if provider == "mock":
            llm_provider = build_offline_mock_provider(rev.commit_sha)
        else:
            try:
                llm_provider = GeminiLLMProvider(model=model) if model else GeminiLLMProvider()
            except LLMProviderError as exc:
                typer.echo(
                    "Error: Gemini provider is not configured (set GEMINI_API_KEY, "
                    "or pass --provider mock for deterministic offline mode).",
                    err=True,
                )
                raise typer.Exit(code=1) from exc

        q_norm = normalize_question(question)
        if not no_cache:
            cached = store.get_cached_answer(
                rev.commit_sha, q_norm, llm_provider.model_name, rev.config_hash
            )
            if cached is not None:
                cached = {**cached, "cached": True, "question": question}
                _emit_ask_output(cached, json_output=json_output)
                return

        chunks = _build_chunks_from_store(store, rev.id)
        lex_index = LexicalIndex(store.conn)
        lex_index.index_chunks(rev.id, chunks)
        rev_graph = build_revision_graph(store, rev.id)
        retriever = HybridRetriever(
            revision_id=rev.id,
            chunks=chunks,
            lexical_index=lex_index,
            graph=rev_graph,
            store=store,
            config=HybridConfig(enable_vector=False, enable_graph_expansion=True),
        )
        snap_root = snapshot.resolve() if snapshot is not None and snapshot.is_dir() else None
        toolbox = InvestigatorToolbox(
            store,
            rev.id,
            retriever=retriever,
            graph=rev_graph,
            snapshot_root=snap_root,
        )
        agent = InvestigatorAgent(llm_provider, toolbox, store, config=InvestigatorConfig())
        try:
            inv = agent.investigate(question)
        except (InvalidModelOutputError, LLMProviderError) as exc:
            typer.echo(f"Error: investigation failed: {redact(str(exc))}", err=True)
            raise typer.Exit(code=1) from exc

        verifier = ClaimVerifier(store, rev.id, graph=rev_graph, snapshot_root=snap_root)
        verified = verifier.verify_answer(inv.answer)

        payload: dict[str, Any] = {
            "revision_id": rev.id,
            "commit_sha": rev.commit_sha,
            "question": question,
            "investigation_id": inv.investigation_id,
            "model": llm_provider.model_name,
            "provider_mode": provider,
            "status": inv.status,
            "cached": False,
            "answer_summary": verified.answer_summary,
            "claims": [
                {
                    "id": vc.claim.id,
                    "text": vc.claim.text,
                    "kind": vc.claim.kind.value,
                    "status": vc.status,
                    "reason": vc.reason,
                    "failures": list(vc.failures),
                    "citations": [
                        {
                            "revision": cit.citation.revision,
                            "path": cit.citation.path,
                            "start_line": cit.citation.start_line,
                            "end_line": cit.citation.end_line,
                            "symbol": cit.citation.symbol,
                            "valid": cit.valid,
                        }
                        for cit in vc.citations
                    ],
                }
                for vc in verified.claims
            ],
            "searched": list(verified.searched),
            "status_counts": verified.status_counts,
            "tool_calls_used": inv.tool_calls_used,
            "tokens_used": inv.tokens_used,
            "missing_note": inv.missing_note,
        }

        if inv.status != "budget_exhausted":
            store.put_cached_answer(
                rev.commit_sha,
                q_norm,
                llm_provider.model_name,
                rev.config_hash,
                payload,
            )

        _emit_ask_output(payload, json_output=json_output)


def _emit_ask_output(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
        return

    cached_tag = " [cached]" if payload.get("cached") else ""
    typer.echo(
        f"Answer (rev {payload['revision_id']} @ {str(payload['commit_sha'])[:12]}, "
        f"model={payload['model']}){cached_tag}"
    )
    typer.echo(f"\n{payload['answer_summary']}\n")

    claims = payload.get("claims", [])
    if claims:
        typer.echo("Claims:")
        for claim in claims:
            status = str(claim["status"])
            cites = [
                f"{c['path']}:{c['start_line']}-{c['end_line']}" for c in claim.get("citations", [])
            ]
            cite_str = f"  ({', '.join(cites)})" if cites else ""
            typer.echo(f"  - [{status}] {claim['text']}{cite_str}")

    typer.echo(
        f"\nStatus: {payload['status']} | tool_calls={payload['tool_calls_used']} "
        f"| counts={payload['status_counts']}"
    )


# ----------------------------------------------------------------- Evaluation & Demo commands


@app.command("eval")
def cmd_eval(
    config: Annotated[
        str,
        typer.Option(
            "--config",
            help=f"Retrieval configuration ({', '.join(VALID_CONFIGS)}, or 'all').",
        ),
    ],
    split: Annotated[
        str,
        typer.Option("--split", help="Benchmark split to evaluate (dev or test)."),
    ] = "dev",
    dataset: Annotated[
        Path | None,
        typer.Option("--dataset", help="Path to benchmark YAML file."),
    ] = None,
    checkout_dir: Annotated[
        Path | None,
        typer.Option("--checkout-dir", help="Optional pre-checked-out repository directory."),
    ] = None,
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Directory for cached pinned repository checkouts."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Directory to write result JSON/Markdown artifacts."),
    ] = None,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Do not access the network; require cached checkout."),
    ] = False,
    embedder_mode: Annotated[
        str,
        typer.Option("--embedder-mode", help="Embedding backend: auto, real, or fake."),
    ] = "auto",
) -> None:
    """Run one retrieval configuration (or 'all') over a benchmark split."""
    valid_cfgs = (*VALID_CONFIGS, "all")
    if config not in valid_cfgs:
        typer.echo(f"Error: --config must be one of {', '.join(valid_cfgs)}.", err=True)
        raise typer.Exit(code=2)
    if split not in ("dev", "test"):
        typer.echo("Error: --split must be 'dev' or 'test'.", err=True)
        raise typer.Exit(code=2)
    if embedder_mode not in ("auto", "real", "fake"):
        typer.echo("Error: --embedder-mode must be 'auto', 'real', or 'fake'.", err=True)
        raise typer.Exit(code=2)

    root = _default_repo_root()
    ds = dataset or (root / "eval" / "benchmarks" / "flask_questions.yaml")
    cd = cache_dir or (root / "eval" / ".cache" / "repos")
    od = output_dir or (root / "eval" / "results")
    eval_split: EvalSplit = "dev" if split == "dev" else "test"
    emb_mode: EmbedderMode = (
        "auto" if embedder_mode == "auto" else ("real" if embedder_mode == "real" else "fake")
    )

    if config == "all":
        reports, summary_json, summary_md, chart_png = run_ablation_suite(
            dataset_path=ds,
            output_dir=od,
            split=eval_split,
            checkout_dir=checkout_dir,
            cache_dir=cd,
            offline=offline,
            embedder_mode=emb_mode,
        )
        typer.echo(format_ablation_markdown(reports))
        typer.echo(f"Wrote {summary_json}, {summary_md}, and {chart_png}")
        return

    cfg_name: EvalConfigName = config  # type: ignore[assignment]
    report, json_path, md_path = run_eval_from_paths(
        cfg_name,
        dataset_path=ds,
        output_dir=od,
        split=eval_split,
        checkout_dir=checkout_dir,
        cache_dir=cd,
        offline=offline,
        embedder_mode=emb_mode,
    )
    typer.echo(format_eval_markdown(report))
    typer.echo(f"Wrote {json_path} and {md_path}")


@app.command("ablation")
def cmd_ablation(
    split: Annotated[
        str,
        typer.Option("--split", help="Benchmark split to evaluate (dev or test)."),
    ] = "dev",
    dataset: Annotated[
        Path | None,
        typer.Option("--dataset", help="Path to benchmark YAML file."),
    ] = None,
    checkout_dir: Annotated[
        Path | None,
        typer.Option("--checkout-dir", help="Optional pre-checked-out repository directory."),
    ] = None,
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Directory for cached pinned repository checkouts."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Directory to write result JSON/Markdown/chart."),
    ] = None,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Do not access the network; require cached checkout."),
    ] = False,
    embedder_mode: Annotated[
        str,
        typer.Option("--embedder-mode", help="Embedding backend: auto, real, or fake."),
    ] = "auto",
) -> None:
    """Run Configs A-F and write JSONs, markdown table, and bar-chart PNG."""
    cmd_eval(
        config="all",
        split=split,
        dataset=dataset,
        checkout_dir=checkout_dir,
        cache_dir=cache_dir,
        output_dir=output_dir,
        offline=offline,
        embedder_mode=embedder_mode,
    )


@app.command("eval-answers")
def cmd_eval_answers(
    split: Annotated[
        str,
        typer.Option("--split", help="Benchmark split to evaluate (dev or test)."),
    ] = "test",
    provider: Annotated[
        str,
        typer.Option("--provider", help="LLM provider: auto, gemini, or mock."),
    ] = "auto",
    model: Annotated[
        str | None,
        typer.Option("--model", help="Optional LLM model override."),
    ] = None,
    dataset: Annotated[
        Path | None,
        typer.Option("--dataset", help="Path to benchmark YAML file."),
    ] = None,
    checkout_dir: Annotated[
        Path | None,
        typer.Option("--checkout-dir", help="Optional pre-checked-out repository directory."),
    ] = None,
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Directory for cached pinned repository checkouts."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Directory to write answers.json and rubric."),
    ] = None,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Do not access the network; require cached checkout."),
    ] = False,
    rubric_sample_size: Annotated[
        int | None,
        typer.Option("--rubric-sample-size", help="Number of answers in human rubric sheet."),
    ] = None,
) -> None:
    """Run InvestigatorAgent + ClaimVerifier over a split and write answers.json + rubric."""
    if split not in ("dev", "test"):
        typer.echo("Error: --split must be 'dev' or 'test'.", err=True)
        raise typer.Exit(code=2)
    if provider not in ("auto", "gemini", "mock"):
        typer.echo("Error: --provider must be 'auto', 'gemini', or 'mock'.", err=True)
        raise typer.Exit(code=2)

    root = _default_repo_root()
    ds = dataset or (root / "eval" / "benchmarks" / "flask_questions.yaml")
    cd = cache_dir or (root / "eval" / ".cache" / "repos")
    od = output_dir or (root / "eval" / "results")
    eval_split: EvalSplit = "dev" if split == "dev" else "test"
    provider_mode: ProviderMode = (
        "auto" if provider == "auto" else ("gemini" if provider == "gemini" else "mock")
    )

    ans_report, json_path, md_path, rubric_path = run_answer_eval_from_paths(
        dataset_path=ds,
        output_dir=od,
        split=eval_split,
        provider_mode=provider_mode,
        model=model,
        checkout_dir=checkout_dir,
        cache_dir=cd,
        offline=offline,
        rubric_sample_size=rubric_sample_size,
    )
    typer.echo(format_answer_eval_markdown(ans_report))
    typer.echo(f"Wrote {json_path}, {md_path}, and {rubric_path}")


@app.command("eval-impact")
def cmd_eval_impact(
    repo_path: Annotated[
        Path,
        typer.Option("--repo-path", help="Path to a local git checkout with commit history."),
    ],
    commit_sha: Annotated[
        str,
        typer.Option("--commit-sha", help="Pinned 40-hex commit SHA to evaluate at."),
    ],
    repo_name: Annotated[
        str,
        typer.Option("--repo-name", help="Repository display name."),
    ] = "flask",
    canonical_url: Annotated[
        str,
        typer.Option("--canonical-url", help="Canonical GitHub URL for the repository."),
    ] = "https://github.com/pallets/flask",
    depth: Annotated[
        int,
        typer.Option("--depth", help="Impact traversal depth (1..6)."),
    ] = 2,
    eval_commits: Annotated[
        int,
        typer.Option("--eval-commits", help="Number of recent non-merge commits to scan."),
    ] = 150,
    cochange_commits: Annotated[
        int,
        typer.Option("--cochange-commits", help="Number of older commits for co-change training."),
    ] = 400,
    max_samples: Annotated[
        int,
        typer.Option("--max-samples", help="Maximum function-change commits to evaluate."),
    ] = 50,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Directory to write impact.json and impact.md."),
    ] = None,
) -> None:
    """Validate tiered impact analysis against git history and write impact.json."""
    root = _default_repo_root()
    od = output_dir or (root / "eval" / "results")
    imp_report = validate_impact_against_history(
        repo_path,
        repo_name=repo_name,
        canonical_url=canonical_url,
        commit_sha=commit_sha,
        max_depth=depth,
        eval_commits=eval_commits,
        cochange_history_commits=cochange_commits,
        max_samples=max_samples,
    )
    json_path, md_path = write_impact_validation_outputs(imp_report, od)
    typer.echo(format_impact_validation_markdown(imp_report))
    typer.echo(f"Wrote {json_path} and {md_path}")


@app.command("mcp")
def cmd_mcp(
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite database (default: .plumbline/plumbline.db)."),
    ] = None,
    revision: Annotated[
        int | None,
        typer.Option("--revision", "-r", help="Default revision ID (defaults to latest ready)."),
    ] = None,
    snapshot: Annotated[
        Path | None,
        typer.Option(
            "--snapshot",
            help="Optional local snapshot directory for exact source-line verification.",
        ),
    ] = None,
    provider: Annotated[
        str,
        typer.Option("--provider", help="LLM provider for ask: auto, gemini, or mock."),
    ] = "auto",
    model: Annotated[
        str | None,
        typer.Option("--model", help="Optional Gemini model override for ask."),
    ] = None,
) -> None:
    """Start the read-only Plumbline MCP server over stdio."""
    if provider not in ("auto", "gemini", "mock"):
        typer.echo("Error: --provider must be one of: auto, gemini, mock.", err=True)
        raise typer.Exit(code=2)
    provider_mode: ProviderMode = (
        "auto" if provider == "auto" else ("gemini" if provider == "gemini" else "mock")
    )
    run_stdio_server(
        MCPServerConfig(
            db_path=_resolve_db_path(db),
            revision_id=revision,
            snapshot_root=snapshot,
            provider_mode=provider_mode,
            model=model,
        )
    )


@app.command("pr-comment")
def cmd_pr_comment(
    base_dir: Annotated[
        Path,
        typer.Option("--base-dir", help="Path to the checked-out PR base directory."),
    ],
    head_dir: Annotated[
        Path,
        typer.Option("--head-dir", help="Path to the checked-out PR head directory."),
    ],
    base_sha: Annotated[
        str | None,
        typer.Option("--base-sha", help="Optional 40-hex base commit SHA."),
    ] = None,
    head_sha: Annotated[
        str | None,
        typer.Option("--head-sha", help="Optional 40-hex head commit SHA."),
    ] = None,
    changed_files: Annotated[
        str | None,
        typer.Option("--changed-files", help="Optional comma-separated changed file paths."),
    ] = None,
    depth: Annotated[
        int,
        typer.Option("--depth", "-d", min=1, max=6, help="Impact traversal depth (1..6)."),
    ] = 2,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run/--no-dry-run",
            help="Print the PR comment to stdout without posting (default: --dry-run).",
        ),
    ] = True,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Optional file path to write the rendered comment."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit structured JSON instead of Markdown."),
    ] = False,
) -> None:
    """Compute PR architectural diff + tiered blast radius and print/save the comment."""
    install_secret_log_filter()
    parsed_changed = (
        [p.strip() for p in changed_files.split(",") if p.strip()]
        if changed_files is not None
        else None
    )
    try:
        report = analyze_pr_blast_radius(
            base_dir,
            head_dir,
            base_sha=base_sha,
            head_sha=head_sha,
            changed_files=parsed_changed,
            depth=depth,
        )
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        typer.echo(f"Error: {redact(str(exc))}", err=True)
        raise typer.Exit(code=1) from exc

    rendered = (
        json.dumps(report.to_dict(), indent=2)
        if json_output
        else render_pr_comment_markdown(report)
    )
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
    if dry_run or output is None:
        typer.echo(rendered, nl=False)


@app.command("export-demo")
def cmd_export_demo(
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Destination directory for static demo JSON files."),
    ] = None,
) -> None:
    """Pre-index demo repositories into static JSON for offline frontend demo mode."""
    root = _default_repo_root()
    od = output_dir or (root / "apps" / "web" / "public" / "demo")
    summary = export_demo_bundle(root, od)
    typer.echo(
        f"Exported {summary.files_written} demo JSON files for "
        f"{', '.join(summary.repo_ids)} into {summary.output_dir}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Entrypoint for ``repopilot`` / ``plumbline`` console scripts and programmatic tests."""
    try:
        app(
            args=list(argv) if argv is not None else None,
            prog_name="repopilot",
            standalone_mode=False,
        )
    except click.exceptions.Exit as exc:
        return int(exc.exit_code)
    except click.ClickException as exc:
        exc.show()
        return int(exc.exit_code)
    except SystemExit as exc:
        if exc.code is None:
            return 0
        return int(exc.code) if isinstance(exc.code, int) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

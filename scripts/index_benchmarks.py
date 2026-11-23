"""Clone (or reuse cached) pinned benchmark repositories and index them into SQLite offline.

Usage:
    python scripts/index_benchmarks.py --manifest eval/benchmarks/repos.yaml --repo flask
    python scripts/index_benchmarks.py --offline --cache-dir eval/.cache/repos

In online mode, each repository is fetched via Plumbline's hardened fetcher pinned to the
exact 40-hex commit SHA from the manifest, copied into ``<cache-dir>/<name>``, and indexed
into ``<db-dir>/<name>.sqlite``. In ``--offline`` mode, no network calls are made and the
existing checkout under ``<cache-dir>/<name>`` is indexed directly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_SRC = ROOT / "apps" / "api" / "src"
if str(API_SRC) not in sys.path:
    sys.path.insert(0, str(API_SRC))

from plumbline.db.connection import apply_migrations, connect  # noqa: E402
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn, RevisionStatus  # noqa: E402
from plumbline.db.store import Store  # noqa: E402
from plumbline.eval.schema import BenchmarkRepoRef, load_benchmark_repos  # noqa: E402
from plumbline.ingest import collect_revision_edges, persist_parsed_revision  # noqa: E402
from plumbline.ingest.fetcher import fetch_snapshot  # noqa: E402
from plumbline.ingest.scanner import ScanLimits, scan_snapshot  # noqa: E402
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot  # noqa: E402
from plumbline.security.url_validator import validate_repo_url  # noqa: E402

PARSER_VERSION = "0.4.0"


def _config_hash(limits: ScanLimits) -> str:
    payload = json.dumps(
        {
            "max_files": limits.max_files,
            "max_file_bytes": limits.max_file_bytes,
            "max_total_bytes": limits.max_total_bytes,
            "parser_version": PARSER_VERSION,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def ensure_cached_checkout(
    repo: BenchmarkRepoRef,
    cache_dir: Path,
    *,
    offline: bool = False,
) -> Path:
    """Return the local directory containing the pinned checkout for ``repo``."""
    target = cache_dir / repo.name / repo.commit_sha
    if target.is_dir():
        return target
    if offline:
        raise FileNotFoundError(
            f"Offline mode enabled, but cached checkout does not exist at {target}. "
            "Run once without --offline to populate the cache."
        )

    validated = validate_repo_url(repo.canonical_url)
    target.parent.mkdir(parents=True, exist_ok=True)
    with fetch_snapshot(validated, ref=repo.commit_sha) as snapshot:
        shutil.copytree(
            snapshot.path,
            target,
            ignore=shutil.ignore_patterns(".git"),
        )
    return target


def index_checkout_to_sqlite(
    repo: BenchmarkRepoRef,
    checkout_dir: Path,
    db_path: Path,
    *,
    limits: ScanLimits | None = None,
) -> dict[str, int | str]:
    """Scan, parse, resolve, and persist a local checkout into SQLite."""
    scan_limits = limits or ScanLimits()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        apply_migrations(conn)
        store = Store(conn)

        repo_row = store.find_repository_by_url(repo.canonical_url)
        if repo_row is None:
            display = repo.canonical_url.removeprefix("https://github.com/")
            repo_row = store.add_repository(
                RepositoryIn(canonical_url=repo.canonical_url, display_name=display)
            )

        cfg = _config_hash(scan_limits)
        rev = store.find_revision_or_none(repo_row.id, repo.commit_sha, cfg)
        if rev is None:
            rev = store.add_revision(
                RevisionIn(
                    repository_id=repo_row.id,
                    commit_sha=repo.commit_sha,
                    branch_label=repo.ref_label,
                    parser_version=PARSER_VERSION,
                    config_hash=cfg,
                )
            )

        report = scan_snapshot(checkout_dir, scan_limits)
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
                for af in report.allowed
            ],
        )
        registry = ParserRegistry([PythonTreeSitterParser()])
        results, coverage = parse_snapshot(checkout_dir, report.allowed, registry)
        edges = collect_revision_edges(results)
        store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in results})
        store.set_revision_parser_coverage(rev.id, coverage)
        persist_parsed_revision(store, rev.id, checkout_dir, report.allowed, results, edges)
        store.set_revision_status(rev.id, RevisionStatus.READY)

        return {
            "repo": repo.name,
            "commit_sha": repo.commit_sha,
            "revision_id": rev.id,
            "files": len(report.allowed),
            "symbols": len(store.list_symbols(rev.id)),
            "edges": len(store.list_edges(rev.id)),
            "db_path": str(db_path),
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clone and index pinned benchmark repositories.")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=ROOT / "eval" / "benchmarks" / "repos.yaml",
        help="Path to repos.yaml manifest.",
    )
    parser.add_argument(
        "--repo",
        action="append",
        dest="repos",
        help="Repository name(s) from manifest to index (default: all selected repos).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Index all repositories in the manifest, not only selected ones.",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=ROOT / "eval" / ".cache" / "repos",
        help="Directory for cached pinned checkouts.",
    )
    parser.add_argument(
        "--db-dir",
        type=Path,
        default=ROOT / "eval" / ".cache" / "db",
        help="Directory for indexed SQLite databases.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use cached checkouts only; fail if a checkout is not already cached.",
    )
    args = parser.parse_args(argv)

    manifest = load_benchmark_repos(args.manifest)
    if args.repos:
        targets = [manifest.get(name) for name in args.repos]
    elif args.all:
        targets = list(manifest.repos)
    else:
        targets = [r for r in manifest.repos if r.selected]

    for repo in targets:
        checkout_dir = ensure_cached_checkout(repo, args.cache_dir, offline=args.offline)
        db_path = args.db_dir / f"{repo.name}-{repo.commit_sha[:12]}.sqlite"
        summary = index_checkout_to_sqlite(repo, checkout_dir, db_path)
        print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

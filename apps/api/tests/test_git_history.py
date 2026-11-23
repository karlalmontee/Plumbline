"""Tests for git-history signals: churn, complexity proxy, hotspots, ownership, co-change."""

from __future__ import annotations

import os
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    EdgeIn,
    EdgeOrigin,
    EdgeType,
    FileIn,
    RepositoryIn,
    RevisionIn,
)
from plumbline.db.store import Store
from plumbline.graph import (
    build_history_graph,
    build_revision_graph,
    compute_history_signals,
    persist_history_edges,
    read_bounded_history,
)
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.fetcher import fetch_from
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot


def _git(repo: Path, *args: str, author_name: str = "Alice", author_email: str = "a@ex.com") -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    proc = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _build_scripted_repo(tmp_path: Path) -> Path:
    """Create a local git repository with exact, hand-verifiable history.

    Tracked Python files:
      - ``app/core.py``: 4 branch nodes in ``evaluate`` + 1 in nested ``inner`` (total 5),
        1 branch node in ``helper`` -> file complexity proxy = 6.
      - ``app/service.py``: 2 branch nodes in ``run_job`` -> file complexity proxy = 2.
      - ``app/utils.py``: 0 branch nodes in ``format_tag`` -> file complexity proxy = 0.

    Commits (6 total):
      1. Alice: initial commit touching core.py, service.py, utils.py (3 files)
      2. Alice: touches core.py, service.py (2 files)
      3. Bob:   touches core.py, service.py (2 files)
      4. Alice: touches core.py (1 file)
      5. Carol: touches utils.py (1 file)
      6. Bob:   bulk commit touching 52 files (core.py, service.py, utils.py + 49 noise/*.txt)
                -> MUST be ignored for co-change edges (> 50 files), still counted in churn.

    Expected metrics (window >= 6):
      - Churn: core.py=5, service.py=4, utils.py=3
      - Complexity proxy: core.py=6, service.py=2, utils.py=0
      - Normalised churn: core=5/5=1.0, service=4/5=0.8, utils=3/5=0.6
      - Normalised complexity: core=6/6=1.0, service=2/6=0.3333, utils=0.0
      - Hotspot scores: core=1.0, service=round(0.8*0.3333, 4)=0.2666, utils=0.0
      - Ownership (top_contributor_share):
          core.py:    Alice=3, Bob=2          -> 3/5 = 0.6, contributors=2
          service.py: Alice=2, Bob=2          -> 2/4 = 0.5, contributors=2
          utils.py:   Alice=1, Carol=1, Bob=1 -> 1/3 = 0.3333, contributors=3
      - Co-change (min_support=3, max_files_per_commit=50, commit 6 ignored):
          eligible commits: core=4, service=3, utils=2
          shared (core, service) = 3 -> kept!
            core -> service: confidence = 3/4 = 0.75
            service -> core: confidence = 3/3 = 1.0
          shared (core, utils) = 1, (service, utils) = 1 -> excluded (< 3)
    """
    repo = tmp_path / "scripted_repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "uploadpack.allowFilter", "true")

    app_dir = repo / "app"
    app_dir.mkdir()
    (app_dir / "__init__.py").write_text("", encoding="utf-8")

    core_src = (
        "from app.utils import format_tag\n\n"
        "def evaluate(items: list[int], flag: bool) -> int:\n"
        "    total = 0\n"
        "    def inner(v: int) -> int:\n"
        "        return v if v > 0 else 0\n"
        "    for x in items:\n"
        "        if x > 0 and flag:\n"
        "            total += inner(x)\n"
        "        elif x < 0:\n"
        "            total -= x\n"
        "    return total\n\n"
        "def helper(value: int) -> str:\n"
        "    if value:\n"
        "        return format_tag(str(value))\n"
        "    return ''\n"
    )
    service_src = (
        "from app.core import evaluate\n\n"
        "def run_job(values: list[int]) -> int:\n"
        "    try:\n"
        "        return evaluate(values, True)\n"
        "    except ValueError:\n"
        "        return -1\n"
    )
    utils_src = "def format_tag(label: str) -> str:\n    return f'[{label}]'\n"

    # Commit 1 (Alice): core, service, utils, __init__
    (app_dir / "core.py").write_text(core_src, encoding="utf-8")
    (app_dir / "service.py").write_text(service_src, encoding="utf-8")
    (app_dir / "utils.py").write_text(utils_src, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "c1: initial", author_name="Alice", author_email="alice@secret.dev")

    # Commit 2 (Alice): core + service
    (app_dir / "core.py").write_text(core_src + "# c2\n", encoding="utf-8")
    (app_dir / "service.py").write_text(service_src + "# c2\n", encoding="utf-8")
    _git(repo, "add", "app/core.py", "app/service.py")
    _git(
        repo,
        "commit",
        "-m",
        "c2: core+service",
        author_name="Alice",
        author_email="alice@secret.dev",
    )

    # Commit 3 (Bob): core + service
    (app_dir / "core.py").write_text(core_src + "# c3\n", encoding="utf-8")
    (app_dir / "service.py").write_text(service_src + "# c3\n", encoding="utf-8")
    _git(repo, "add", "app/core.py", "app/service.py")
    _git(repo, "commit", "-m", "c3: core+service", author_name="Bob", author_email="bob@secret.dev")

    # Commit 4 (Alice): core only
    (app_dir / "core.py").write_text(core_src + "# c4\n", encoding="utf-8")
    _git(repo, "add", "app/core.py")
    _git(repo, "commit", "-m", "c4: core", author_name="Alice", author_email="alice@secret.dev")

    # Commit 5 (Carol): utils only
    (app_dir / "utils.py").write_text(utils_src + "# c5\n", encoding="utf-8")
    _git(repo, "add", "app/utils.py")
    _git(repo, "commit", "-m", "c5: utils", author_name="Carol", author_email="carol@secret.dev")

    # Commit 6 (Bob): bulk commit touching 52 files (core, service, utils + 49 noise/*.txt)
    noise_dir = repo / "noise"
    noise_dir.mkdir()
    for i in range(49):
        (noise_dir / f"f_{i:02d}.txt").write_text(f"noise {i}\n", encoding="utf-8")
    (app_dir / "core.py").write_text(core_src + "# c6\n", encoding="utf-8")
    (app_dir / "service.py").write_text(service_src + "# c6\n", encoding="utf-8")
    (app_dir / "utils.py").write_text(utils_src + "# c6\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(
        repo, "commit", "-m", "c6: bulk reformat", author_name="Bob", author_email="bob@secret.dev"
    )

    return repo


def test_git_history_signals_match_scripted_repo_and_separate_edges(tmp_path: Path) -> None:
    repo = _build_scripted_repo(tmp_path)

    # 1. Bounded history works on a blob-less partial clone via fetch_from + git log --name-only
    with fetch_from(
        repo.as_uri(),
        "main",
        allowed_protocol="file",
        history_depth=500,
        partial_clone=True,
    ) as snap:
        commits = read_bounded_history(snap.path, ref=snap.commit_sha, max_commits=500)
        assert len(commits) == 6

        # Respects max_commits bound
        bounded = read_bounded_history(snap.path, ref=snap.commit_sha, max_commits=2)
        assert len(bounded) == 2

        report = scan_snapshot(snap.path, ScanLimits())
        registry = ParserRegistry([PythonTreeSitterParser()])
        results, _coverage = parse_snapshot(snap.path, report.allowed, registry)

        signals = compute_history_signals(
            commits,
            results,
            max_commits=500,
            max_files_per_commit=50,
            min_support=3,
            top_hotspots=10,
        )

        # 2. Churn matches scripted history exactly
        churn_by_path = {c.path: c.commit_count for c in signals.churn}
        assert churn_by_path["app/core.py"] == 5
        assert churn_by_path["app/service.py"] == 4
        assert churn_by_path["app/utils.py"] == 3
        assert churn_by_path["app/__init__.py"] == 1

        # 3. Complexity proxy (branch-node count) matches hand-counted AST branches
        fn_by_qname = {f.qualified_name: f for f in signals.function_complexities}
        # evaluate: for_statement(1) + if_statement(1) + boolean_operator(1) + elif_clause(1) = 4
        # (nested `inner` is NOT double-counted inside `evaluate`)
        assert fn_by_qname["app.core.evaluate"].branch_count == 4
        assert fn_by_qname["app.core.evaluate"].is_proxy is True
        # inner: conditional_expression(1) = 1
        assert fn_by_qname["app.core.evaluate.inner"].branch_count == 1
        # helper: if_statement(1) = 1
        assert fn_by_qname["app.core.helper"].branch_count == 1
        # run_job: except_clause(1) = 1
        assert fn_by_qname["app.service.run_job"].branch_count == 1
        # format_tag: 0 branches
        assert fn_by_qname["app.utils.format_tag"].branch_count == 0

        # 4. Hotspots = normalised_churn * normalised_complexity, ranked descending
        assert signals.hotspots[0].path == "app/core.py"
        assert signals.hotspots[0].churn == 5
        assert signals.hotspots[0].complexity_proxy == 6
        assert signals.hotspots[0].normalised_churn == 1.0
        assert signals.hotspots[0].normalised_complexity == 1.0
        assert signals.hotspots[0].hotspot_score == 1.0

        assert signals.hotspots[1].path == "app/service.py"
        assert signals.hotspots[1].churn == 4
        assert signals.hotspots[1].complexity_proxy == 1
        assert signals.hotspots[1].normalised_churn == 0.8
        assert signals.hotspots[1].normalised_complexity == round(1 / 6, 4)
        assert signals.hotspots[1].hotspot_score == round(0.8 * round(1 / 6, 4), 4)

        # 5. Per-module ownership concentration (aggregate only, zero emails leaked)
        own_by_mod = {o.module_name: o for o in signals.module_ownership}
        assert own_by_mod["app.core"].commit_count == 5
        assert own_by_mod["app.core"].contributor_count == 2
        assert own_by_mod["app.core"].top_contributor_share == 0.6

        assert own_by_mod["app.service"].commit_count == 4
        assert own_by_mod["app.service"].contributor_count == 2
        assert own_by_mod["app.service"].top_contributor_share == 0.5

        assert own_by_mod["app.utils"].commit_count == 3
        assert own_by_mod["app.utils"].contributor_count == 3
        assert own_by_mod["app.utils"].top_contributor_share == round(1 / 3, 4)

        serialized = repr(asdict(signals)) + repr([asdict(c) for c in commits])
        for forbidden in ("alice@secret.dev", "bob@secret.dev", "carol@secret.dev"):
            assert forbidden not in serialized

        # 6. Co-change edges: ignores >50-file bulk commit, enforces min_support=3, historical label
        assert signals.ignored_large_commits == 1
        cc_map = {(e.source_path, e.target_path): e for e in signals.co_changes}
        assert set(cc_map) == {
            ("app/core.py", "app/service.py"),
            ("app/service.py", "app/core.py"),
        }
        assert cc_map[("app/core.py", "app/service.py")].support == 3
        assert cc_map[("app/core.py", "app/service.py")].source_commits == 4
        assert cc_map[("app/core.py", "app/service.py")].confidence == 0.75
        assert cc_map[("app/core.py", "app/service.py")].label == "historical"

        assert cc_map[("app/service.py", "app/core.py")].support == 3
        assert cc_map[("app/service.py", "app/core.py")].source_commits == 3
        assert cc_map[("app/service.py", "app/core.py")].confidence == 1.0
        assert cc_map[("app/service.py", "app/core.py")].label == "historical"

        # 7. Persist and verify history edges are stored & queried separately from structural edges
        conn = connect(":memory:")
        apply_migrations(conn)
        store = Store(conn)
        repo_row = store.add_repository(
            RepositoryIn(canonical_url="https://github.com/owner/hist", display_name="owner/hist")
        )
        rev = store.add_revision(
            RevisionIn(
                repository_id=repo_row.id,
                commit_sha=snap.commit_sha,
                parser_version="0.3.0",
                config_hash="cfg-hist",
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
                for af in report.allowed
            ],
        )
        structural_edges = collect_revision_edges(results)
        persist_parsed_revision(store, rev.id, snap.path, report.allowed, results, structural_edges)
        persisted_hist = persist_history_edges(store, rev.id, signals.co_changes)
        assert len(persisted_hist) == 2
        assert all(
            e.edge_type is EdgeType.CO_CHANGES_WITH and e.origin is EdgeOrigin.HISTORY
            for e in persisted_hist
        )

        # Structural graph contains ZERO historical edges
        struct_graph = build_revision_graph(store, rev.id)
        assert all(
            e["edge_type"] is not EdgeType.CO_CHANGES_WITH and e["label"] == "structural"
            for e in struct_graph.symbol_edges()
        )
        assert all(
            e["edge_type"] is not EdgeType.CO_CHANGES_WITH for e in struct_graph.file_edges()
        )

        # History graph contains ONLY CO_CHANGES_WITH edges labelled "historical"
        hist_graph = build_history_graph(store, rev.id)
        assert len(hist_graph.symbol_edges()) == 2
        assert all(
            e["edge_type"] is EdgeType.CO_CHANGES_WITH
            and e["origin"] is EdgeOrigin.HISTORY
            and e["label"] == "historical"
            for e in hist_graph.symbol_edges()
        )
        assert {(e["source"], e["target"]) for e in hist_graph.file_edges()} == {
            ("app/core.py", "app/service.py"),
            ("app/service.py", "app/core.py"),
        }

        # replace_history_edges rejects structural edges
        syms = store.list_symbols(rev.id)
        with pytest.raises(ValueError, match="CO_CHANGES_WITH"):
            store.replace_history_edges(
                rev.id,
                [
                    EdgeIn(
                        revision_id=rev.id,
                        source_id=syms[0].id,
                        target_id=syms[1].id,
                        edge_type=EdgeType.IMPORTS,
                        origin=EdgeOrigin.PARSER,
                        confidence=1.0,
                    )
                ],
            )

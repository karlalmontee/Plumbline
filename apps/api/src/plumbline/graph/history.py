"""Git-history signals: churn, complexity proxy, hotspots, ownership, and co-change (step 19).

Implements Spec Section 8 deterministically without any LLM:
  - Bounded commit-history window (default last 500 commits) read via ``git log --name-only``
    so blob-less partial clones (``--filter=blob:none``) work without downloading historical blobs.
  - Churn per file: commits touching each file in the analysed window.
  - Complexity proxy per function: Tree-sitter branch-node count (explicitly labelled as a proxy).
  - Hotspot score: ``normalised_churn * normalised_complexity``, ranked descending (top 10).
  - Ownership concentration: per-module share of commits by the top contributor (aggregate only;
    raw contributor emails are hashed immediately and never stored or returned).
  - Co-change edges (``CO_CHANGES_WITH``, ``origin=history``, labelled ``historical``):
    files changed together with minimum support, ignoring commits touching more than 50 files,
    stored and queried separately from structural dependency edges.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Literal

from plumbline.db.models import Edge, EdgeIn, EdgeOrigin, EdgeType, SymbolKind
from plumbline.db.store import Store
from plumbline.parser.base import ParseResult

DEFAULT_MAX_COMMITS = 500
DEFAULT_MAX_FILES_PER_COMMIT = 50
DEFAULT_MIN_CO_CHANGE_SUPPORT = 3
DEFAULT_TOP_HOTSPOTS = 10

_COMMIT_MARKER = "__PLUMBLINE_COMMIT__"
_COMPLEXITY_PROXY_NOTE = (
    "Tree-sitter branch-node count (complexity proxy, not formal cyclomatic complexity)"
)


@dataclass(frozen=True, slots=True)
class CommitRecord:
    """One commit from a bounded ``git log --name-only`` window (no raw emails retained)."""

    sha: str
    author_hash: str
    files: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FileChurn:
    """Number of commits touching a tracked file within the analysed history window."""

    path: str
    commit_count: int


@dataclass(frozen=True, slots=True)
class FunctionComplexity:
    """Tree-sitter branch-node complexity proxy for a single function or method."""

    path: str
    module_name: str
    qualified_name: str
    start_line: int
    end_line: int
    branch_count: int
    is_proxy: bool = True
    proxy_note: str = _COMPLEXITY_PROXY_NOTE


@dataclass(frozen=True, slots=True)
class Hotspot:
    """Ranked file hotspot combining normalised churn and normalised complexity proxy."""

    path: str
    module_name: str | None
    churn: int
    complexity_proxy: int
    normalised_churn: float
    normalised_complexity: float
    hotspot_score: float


@dataclass(frozen=True, slots=True)
class ModuleOwnership:
    """Aggregate ownership concentration for one module (no contributor emails or names)."""

    module_name: str
    path: str
    commit_count: int
    contributor_count: int
    top_contributor_share: float


@dataclass(frozen=True, slots=True)
class CoChangeEdge:
    """Directed historical co-change correlation between two files (not a dependency)."""

    source_path: str
    target_path: str
    support: int
    source_commits: int
    confidence: float
    label: Literal["historical"] = "historical"


@dataclass(frozen=True, slots=True)
class GitHistorySignals:
    """All deterministic git-history signals computed for a bounded commit window."""

    max_commits: int
    commits_analysed: int
    ignored_large_commits: int
    max_files_per_commit: int
    min_support: int
    churn: tuple[FileChurn, ...]
    function_complexities: tuple[FunctionComplexity, ...]
    hotspots: tuple[Hotspot, ...]
    module_ownership: tuple[ModuleOwnership, ...]
    co_changes: tuple[CoChangeEdge, ...]


def _hash_author_identity(raw_identity: str) -> str:
    """Hash raw author email/identity immediately so PII never leaves the log parser."""
    normalized = raw_identity.strip().lower().encode("utf-8", errors="replace")
    return hashlib.sha256(normalized).hexdigest()[:16]


def _normalize_git_path(raw: str) -> str:
    cleaned = raw.strip().strip('"').replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _hardened_git_env(empty_dir: Path, empty_config: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for key in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PATHEXT"):
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(empty_config),
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
            "GIT_LFS_SKIP_SMUDGE": "1",
            "HOME": str(empty_dir),
            "USERPROFILE": str(empty_dir),
            "XDG_CONFIG_HOME": str(empty_dir),
            "LC_ALL": "C",
        }
    )
    return env


def parse_name_only_log(raw_log: str) -> list[CommitRecord]:
    """Parse ``git log --name-only`` output formatted with ``_COMMIT_MARKER``."""
    commits: list[CommitRecord] = []
    current_sha: str | None = None
    current_author_hash: str | None = None
    current_files: list[str] = []
    seen_in_commit: set[str] = set()

    def _flush() -> None:
        if current_sha is not None and current_author_hash is not None:
            commits.append(
                CommitRecord(
                    sha=current_sha,
                    author_hash=current_author_hash,
                    files=tuple(current_files),
                )
            )

    for line in raw_log.splitlines():
        if line.startswith(_COMMIT_MARKER + "\x1f"):
            _flush()
            parts = line.split("\x1f", 2)
            current_sha = parts[1].strip() if len(parts) > 1 else ""
            raw_author = parts[2] if len(parts) > 2 else ""
            current_author_hash = _hash_author_identity(raw_author)
            current_files = []
            seen_in_commit = set()
        else:
            stripped = line.strip()
            if not stripped or current_sha is None:
                continue
            rel_path = _normalize_git_path(stripped)
            if rel_path and rel_path not in seen_in_commit:
                seen_in_commit.add(rel_path)
                current_files.append(rel_path)

    _flush()
    return commits


def read_bounded_history(
    repo_path: Path,
    *,
    ref: str = "HEAD",
    max_commits: int = DEFAULT_MAX_COMMITS,
    timeout_seconds: float = 30.0,
    git_cmd: Sequence[str] = ("git",),
) -> list[CommitRecord]:
    """Read up to ``max_commits`` commits using ``git log --name-only``.

    Uses ``--name-only`` without diffing file contents so blob-less partial clones
    (``--filter=blob:none``) succeed without fetching historical blobs.
    """
    if max_commits < 1:
        raise ValueError("max_commits must be >= 1")

    scratch = Path(tempfile.mkdtemp(prefix="plumbline-hist-"))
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
            f"--max-count={max_commits}",
            "--name-only",
            "--no-renames",
            f"--pretty=format:{_COMMIT_MARKER}%x1f%H%x1f%aE",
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
            stderr_tail = proc.stderr.strip()[-400:]
            raise RuntimeError(f"git log failed (exit {proc.returncode}): {stderr_tail}")
        return parse_name_only_log(proc.stdout)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def compute_history_signals(
    commits: Sequence[CommitRecord],
    results: Sequence[ParseResult],
    *,
    max_commits: int = DEFAULT_MAX_COMMITS,
    max_files_per_commit: int = DEFAULT_MAX_FILES_PER_COMMIT,
    min_support: int = DEFAULT_MIN_CO_CHANGE_SUPPORT,
    top_hotspots: int = DEFAULT_TOP_HOTSPOTS,
) -> GitHistorySignals:
    """Compute churn, complexity proxy, hotspots, ownership concentration, and co-change edges."""
    if max_files_per_commit < 1:
        raise ValueError("max_files_per_commit must be >= 1")
    if min_support < 1:
        raise ValueError("min_support must be >= 1")

    window = commits[:max_commits]
    path_to_module = {r.path: r.module_name for r in results}
    tracked_paths = set(path_to_module)

    # 1. Complexity proxy per function/method (Tree-sitter branch-node count).
    fn_complexities: list[FunctionComplexity] = []
    file_complexity_totals: dict[str, int] = dict.fromkeys(tracked_paths, 0)
    for res in results:
        for sym in res.symbols:
            if sym.kind not in (SymbolKind.FUNCTION, SymbolKind.METHOD):
                continue
            fn_complexities.append(
                FunctionComplexity(
                    path=res.path,
                    module_name=res.module_name,
                    qualified_name=sym.qualified_name,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    branch_count=sym.branch_count,
                )
            )
            file_complexity_totals[res.path] = (
                file_complexity_totals.get(res.path, 0) + sym.branch_count
            )
    fn_complexities.sort(key=lambda f: (-f.branch_count, f.path, f.start_line, f.qualified_name))

    # 2. Churn per file, per-module author commit counts, and co-change counts.
    churn_counts: Counter[str] = Counter()
    module_author_commits: dict[str, Counter[str]] = defaultdict(Counter)
    co_change_eligible_commits: Counter[str] = Counter()
    shared_pair_commits: Counter[tuple[str, str]] = Counter()
    ignored_large_commits = 0

    for commit in window:
        touched_tracked = sorted(p for p in commit.files if p in tracked_paths)
        for path in touched_tracked:
            churn_counts[path] += 1
            module_author_commits[path][commit.author_hash] += 1

        if len(commit.files) > max_files_per_commit:
            ignored_large_commits += 1
            continue

        for path in touched_tracked:
            co_change_eligible_commits[path] += 1
        for path_a, path_b in combinations(touched_tracked, 2):
            shared_pair_commits[(path_a, path_b)] += 1

    churn_list = tuple(
        FileChurn(path=p, commit_count=churn_counts.get(p, 0))
        for p in sorted(tracked_paths, key=lambda p: (-churn_counts.get(p, 0), p))
    )

    # 3. Hotspot score = normalised churn * normalised complexity proxy (top N).
    max_churn = max((churn_counts.get(p, 0) for p in tracked_paths), default=0)
    max_complexity = max((file_complexity_totals.get(p, 0) for p in tracked_paths), default=0)

    all_hotspots: list[Hotspot] = []
    for path in sorted(tracked_paths):
        ch = churn_counts.get(path, 0)
        cx = file_complexity_totals.get(path, 0)
        norm_ch = round(ch / max_churn, 4) if max_churn > 0 else 0.0
        norm_cx = round(cx / max_complexity, 4) if max_complexity > 0 else 0.0
        score = round(norm_ch * norm_cx, 4)
        all_hotspots.append(
            Hotspot(
                path=path,
                module_name=path_to_module.get(path),
                churn=ch,
                complexity_proxy=cx,
                normalised_churn=norm_ch,
                normalised_complexity=norm_cx,
                hotspot_score=score,
            )
        )
    all_hotspots.sort(key=lambda h: (-h.hotspot_score, -h.churn, -h.complexity_proxy, h.path))
    top_hotspot_tuple = tuple(all_hotspots[:top_hotspots])

    # 4. Per-module ownership concentration (aggregate only, zero emails/names).
    ownership_list: list[ModuleOwnership] = []
    for path in sorted(tracked_paths):
        author_counts = module_author_commits.get(path, Counter())
        total = sum(author_counts.values())
        top_count = max(author_counts.values(), default=0)
        share = round(top_count / total, 4) if total > 0 else 0.0
        ownership_list.append(
            ModuleOwnership(
                module_name=path_to_module[path],
                path=path,
                commit_count=total,
                contributor_count=len(author_counts),
                top_contributor_share=share,
            )
        )
    ownership_list.sort(key=lambda o: (-o.top_contributor_share, -o.commit_count, o.module_name))

    # 5. Historical CO_CHANGES_WITH edges (support >= min_support).
    co_changes: list[CoChangeEdge] = []
    for (path_a, path_b), support in sorted(shared_pair_commits.items()):
        if support < min_support:
            continue
        commits_a = co_change_eligible_commits[path_a]
        commits_b = co_change_eligible_commits[path_b]
        if commits_a > 0:
            co_changes.append(
                CoChangeEdge(
                    source_path=path_a,
                    target_path=path_b,
                    support=support,
                    source_commits=commits_a,
                    confidence=round(support / commits_a, 4),
                )
            )
        if commits_b > 0:
            co_changes.append(
                CoChangeEdge(
                    source_path=path_b,
                    target_path=path_a,
                    support=support,
                    source_commits=commits_b,
                    confidence=round(support / commits_b, 4),
                )
            )
    co_changes.sort(key=lambda e: (-e.support, -e.confidence, e.source_path, e.target_path))

    return GitHistorySignals(
        max_commits=max_commits,
        commits_analysed=len(window),
        ignored_large_commits=ignored_large_commits,
        max_files_per_commit=max_files_per_commit,
        min_support=min_support,
        churn=churn_list,
        function_complexities=tuple(fn_complexities),
        hotspots=top_hotspot_tuple,
        module_ownership=tuple(ownership_list),
        co_changes=tuple(co_changes),
    )


def persist_history_edges(
    store: Store,
    revision_id: int,
    co_changes: Sequence[CoChangeEdge],
) -> list[Edge]:
    """Persist ``CO_CHANGES_WITH`` edges (``origin=history``) separately from structural edges."""
    files_by_id = {f.id: f.path for f in store.list_files(revision_id) if f.skip_reason is None}
    module_sym_id_by_path: dict[str, int] = {}
    for sym in store.list_symbols(revision_id):
        if sym.kind is SymbolKind.MODULE:
            path = files_by_id.get(sym.file_id)
            if path is not None:
                module_sym_id_by_path[path] = sym.id

    edge_ins: list[EdgeIn] = []
    seen: set[tuple[int, int]] = set()
    for cc in co_changes:
        src_id = module_sym_id_by_path.get(cc.source_path)
        dst_id = module_sym_id_by_path.get(cc.target_path)
        if src_id is None or dst_id is None or src_id == dst_id:
            continue
        pair = (src_id, dst_id)
        if pair in seen:
            continue
        seen.add(pair)
        edge_ins.append(
            EdgeIn(
                revision_id=revision_id,
                source_id=src_id,
                target_id=dst_id,
                edge_type=EdgeType.CO_CHANGES_WITH,
                origin=EdgeOrigin.HISTORY,
                resolution_method=None,
                confidence=cc.confidence,
                evidence_file_id=None,
                evidence_start=None,
                evidence_end=None,
            )
        )

    return store.replace_history_edges(revision_id, edge_ins)

"""Reproducible retrieval evaluation runner for ablation configs (step 23)."""

from __future__ import annotations

import json
import math
import re
import shutil
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from plumbline.db.connection import apply_migrations, connect
from plumbline.eval.metrics import RetrievalMetricsReport, RetrievedItem, evaluate_retrieval
from plumbline.eval.schema import BenchmarkDataset, EvalSplit, load_benchmark_dataset
from plumbline.ingest.fetcher import fetch_snapshot
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot
from plumbline.search import ChunkSpec, LexicalIndex, build_contextual_chunks, build_naive_chunks
from plumbline.security.url_validator import validate_repo_url

EvalConfigName = Literal["naive", "lexical"]
VALID_CONFIGS: tuple[EvalConfigName, ...] = ("naive", "lexical")

_NAIVE_WORD_RE = re.compile(r"[A-Za-z0-9_]+")


@dataclass(frozen=True, slots=True)
class EvalRunReport:
    """Complete result of running one retrieval config over a benchmark split."""

    config: EvalConfigName
    repo_name: str
    canonical_url: str
    commit_sha: str
    split: EvalSplit
    query_count: int
    unanswerable_count: int
    chunk_count: int
    index_time_ms: float
    p50_latency_ms: float
    p95_latency_ms: float
    file_metrics: RetrievalMetricsReport
    symbol_metrics: RetrievalMetricsReport

    def to_dict(self) -> dict[str, Any]:
        return {
            "config": self.config,
            "repo_name": self.repo_name,
            "canonical_url": self.canonical_url,
            "commit_sha": self.commit_sha,
            "split": self.split,
            "query_count": self.query_count,
            "unanswerable_count": self.unanswerable_count,
            "chunk_count": self.chunk_count,
            "index_time_ms": round(self.index_time_ms, 2),
            "p50_latency_ms": round(self.p50_latency_ms, 2),
            "p95_latency_ms": round(self.p95_latency_ms, 2),
            "file_metrics": {
                "recall_at_5": round(self.file_metrics.recall_at_5, 4),
                "recall_at_10": round(self.file_metrics.recall_at_10, 4),
                "mrr": round(self.file_metrics.mrr, 4),
            },
            "symbol_metrics": {
                "recall_at_5": round(self.symbol_metrics.recall_at_5, 4),
                "recall_at_10": round(self.symbol_metrics.recall_at_10, 4),
                "mrr": round(self.symbol_metrics.mrr, 4),
            },
            "per_query": [
                {
                    "question_id": r.question_id,
                    "file_recall_at_5": round(r.recall_at_5, 4),
                    "file_recall_at_10": round(r.recall_at_10, 4),
                    "file_rr": round(r.reciprocal_rank, 4),
                    "first_relevant_rank": r.first_relevant_rank,
                }
                for r in self.file_metrics.per_query
            ],
        }


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


class _NaiveFTSIndex:
    """Plain whitespace/lowercased FTS5 baseline over fixed 40-line windows (no code splitting)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        with self._conn:
            self._conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS naive_fts USING fts5("
                "  path UNINDEXED, start_line UNINDEXED, end_line UNINDEXED, body"
                ")"
            )

    def index_chunks(self, chunks: Sequence[ChunkSpec]) -> int:
        rows = [(c.path, str(c.start_line), str(c.end_line), c.text) for c in chunks]
        with self._conn:
            self._conn.execute("DELETE FROM naive_fts")
            if rows:
                self._conn.executemany(
                    "INSERT INTO naive_fts (path, start_line, end_line, body) VALUES (?, ?, ?, ?)",
                    rows,
                )
        return len(rows)

    def search(self, query: str, *, limit: int = 10) -> list[RetrievedItem]:
        words = list(dict.fromkeys(m.group(0).lower() for m in _NAIVE_WORD_RE.finditer(query)))
        if not words:
            return []
        fts_q = " OR ".join(f'"{w}"' for w in words)
        rows = self._conn.execute(
            "SELECT path, start_line, end_line, bm25(naive_fts) AS rank_score"
            " FROM naive_fts"
            " WHERE naive_fts MATCH ?"
            " ORDER BY rank_score ASC, path ASC, CAST(start_line AS INTEGER) ASC"
            " LIMIT ?",
            (fts_q, limit),
        ).fetchall()
        return [
            RetrievedItem(
                path=str(r["path"]),
                symbol=None,
                start_line=int(r["start_line"]),
                end_line=int(r["end_line"]),
                score=round(-float(r["rank_score"]), 6),
            )
            for r in rows
        ]


def ensure_dataset_checkout(
    dataset: BenchmarkDataset,
    cache_dir: Path,
    *,
    offline: bool = False,
) -> Path:
    """Ensure a pinned local checkout exists for ``dataset`` under ``cache_dir``."""
    target = cache_dir / dataset.repo_name / dataset.commit_sha
    if target.is_dir():
        return target
    if offline:
        raise FileNotFoundError(
            f"Offline mode enabled, but checkout not found at {target}. "
            "Run once without --offline to fetch the pinned commit."
        )
    validated = validate_repo_url(dataset.canonical_url)
    target.parent.mkdir(parents=True, exist_ok=True)
    with fetch_snapshot(validated, ref=dataset.commit_sha) as snap:
        shutil.copytree(snap.path, target, ignore=shutil.ignore_patterns(".git"))
    return target


def run_eval_config(
    config: EvalConfigName,
    dataset: BenchmarkDataset,
    checkout_dir: Path,
    *,
    split: EvalSplit = "dev",
    top_k: int = 10,
    scan_limits: ScanLimits | None = None,
) -> EvalRunReport:
    """Run one retrieval configuration over ``dataset``'s ``split`` and return metrics."""
    if config not in VALID_CONFIGS:
        raise ValueError(f"Unsupported eval config {config!r}; choose from {VALID_CONFIGS}")

    limits = scan_limits or ScanLimits()
    split_questions = dataset.by_split(split)
    answerable_questions = [q for q in split_questions if q.answerable]
    unanswerable_count = len(split_questions) - len(answerable_questions)

    conn = connect(":memory:")
    try:
        apply_migrations(conn)

        t0 = time.perf_counter()
        report = scan_snapshot(checkout_dir, limits)
        chunks: list[ChunkSpec] = []

        if config == "naive":
            for af in report.allowed:
                raw = (checkout_dir / af.path).read_bytes().decode("utf-8", errors="replace")
                chunks.extend(build_naive_chunks(af.path, raw))
            naive_idx = _NaiveFTSIndex(conn)
            chunk_count = naive_idx.index_chunks(chunks)
            index_time_ms = (time.perf_counter() - t0) * 1000.0

            results_by_qid: dict[str, list[RetrievedItem]] = {}
            latencies_ms: list[float] = []
            for q in answerable_questions:
                qt0 = time.perf_counter()
                results_by_qid[q.id] = naive_idx.search(q.question, limit=top_k)
                latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
        else:
            registry = ParserRegistry([PythonTreeSitterParser()])
            parse_results, _coverage = parse_snapshot(checkout_dir, report.allowed, registry)
            parsed_by_path = {r.path: r for r in parse_results}
            for af in report.allowed:
                raw = (checkout_dir / af.path).read_bytes().decode("utf-8", errors="replace")
                parsed = parsed_by_path.get(af.path)
                syms = parsed.symbols if parsed is not None else ()
                chunks.extend(build_contextual_chunks(af.path, raw, syms))

            lex_idx = LexicalIndex(conn)
            chunk_count = lex_idx.index_chunks(revision_id=1, chunks=chunks)
            index_time_ms = (time.perf_counter() - t0) * 1000.0

            results_by_qid = {}
            latencies_ms = []
            for q in answerable_questions:
                qt0 = time.perf_counter()
                hits = lex_idx.search(revision_id=1, query=q.question, limit=top_k)
                latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
                results_by_qid[q.id] = [
                    RetrievedItem(
                        path=h.path,
                        symbol=h.qualified_name,
                        start_line=h.start_line,
                        end_line=h.end_line,
                        score=h.score,
                    )
                    for h in hits
                ]

        file_metrics = evaluate_retrieval(answerable_questions, results_by_qid, match_by="file")
        symbol_metrics = evaluate_retrieval(answerable_questions, results_by_qid, match_by="symbol")

        return EvalRunReport(
            config=config,
            repo_name=dataset.repo_name,
            canonical_url=dataset.canonical_url,
            commit_sha=dataset.commit_sha,
            split=split,
            query_count=len(answerable_questions),
            unanswerable_count=unanswerable_count,
            chunk_count=chunk_count,
            index_time_ms=index_time_ms,
            p50_latency_ms=_percentile(latencies_ms, 50.0),
            p95_latency_ms=_percentile(latencies_ms, 95.0),
            file_metrics=file_metrics,
            symbol_metrics=symbol_metrics,
        )
    finally:
        conn.close()


def format_eval_markdown(report: EvalRunReport) -> str:
    """Format an ``EvalRunReport`` as a GitHub-flavored Markdown summary table."""
    lines = [
        f"# Eval Results: `{report.config}` ({report.repo_name} @ `{report.commit_sha[:12]}`)",
        "",
        f"- **Split:** `{report.split}` ({report.query_count} answerable, "
        f"{report.unanswerable_count} unanswerable skipped)",
        f"- **Chunks indexed:** {report.chunk_count}",
        f"- **Index time:** {report.index_time_ms:.2f} ms",
        (
            f"- **Query latency:** p50={report.p50_latency_ms:.2f} ms, "
            f"p95={report.p95_latency_ms:.2f} ms"
        ),
        "",
        "| Config | Match | Recall@5 | Recall@10 | MRR |",
        "| :--- | :--- | ---: | ---: | ---: |",
        f"| `{report.config}` | file | {report.file_metrics.recall_at_5:.4f} | "
        f"{report.file_metrics.recall_at_10:.4f} | {report.file_metrics.mrr:.4f} |",
        f"| `{report.config}` | symbol | {report.symbol_metrics.recall_at_5:.4f} | "
        f"{report.symbol_metrics.recall_at_10:.4f} | {report.symbol_metrics.mrr:.4f} |",
        "",
        "| Question ID | File R@5 | File R@10 | File RR | First Relevant Rank |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for q in report.file_metrics.per_query:
        rank_str = "-" if q.first_relevant_rank is None else str(q.first_relevant_rank)
        lines.append(
            f"| `{q.question_id}` | {q.recall_at_5:.4f} | {q.recall_at_10:.4f} | "
            f"{q.reciprocal_rank:.4f} | {rank_str} |"
        )
    return "\n".join(lines) + "\n"


def write_eval_outputs(report: EvalRunReport, output_dir: Path) -> tuple[Path, Path]:
    """Write ``<config>.json`` and ``<config>.md`` under ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{report.config}.json"
    md_path = output_dir / f"{report.config}.md"
    json_path.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
    md_path.write_text(format_eval_markdown(report), encoding="utf-8")
    return json_path, md_path


def run_eval_from_paths(
    config: EvalConfigName,
    *,
    dataset_path: Path,
    output_dir: Path,
    split: EvalSplit = "dev",
    checkout_dir: Path | None = None,
    cache_dir: Path | None = None,
    offline: bool = False,
) -> tuple[EvalRunReport, Path, Path]:
    """Load dataset, resolve checkout, run config, and write JSON + Markdown outputs."""
    dataset = load_benchmark_dataset(dataset_path)
    resolved_checkout = (
        checkout_dir
        if checkout_dir is not None
        else ensure_dataset_checkout(
            dataset,
            cache_dir or (dataset_path.parents[1] / ".cache" / "repos"),
            offline=offline,
        )
    )
    report = run_eval_config(config, dataset, resolved_checkout, split=split)
    json_path, md_path = write_eval_outputs(report, output_dir)
    return report, json_path, md_path

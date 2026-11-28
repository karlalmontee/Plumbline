"""Reproducible retrieval evaluation and A-F ablation runner (steps 23 & 26)."""

from __future__ import annotations

import importlib.util
import json
import math
import shutil
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn
from plumbline.db.store import Store
from plumbline.eval.chart import render_ablation_bar_chart
from plumbline.eval.metrics import RetrievalMetricsReport, RetrievedItem, evaluate_retrieval
from plumbline.eval.schema import BenchmarkDataset, EvalSplit, load_benchmark_dataset
from plumbline.graph import build_revision_graph
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.fetcher import fetch_snapshot
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import (
    JavaScriptTreeSitterParser,
    ParserRegistry,
    PythonTreeSitterParser,
    TypeScriptTreeSitterParser,
    parse_snapshot,
)
from plumbline.search import (
    BGE_SMALL_MODEL,
    MINILM_MODEL,
    UNIXCODER_MODEL,
    BgeSmallEmbedder,
    ChunkSpec,
    CodeEmbedder,
    EmbeddingAdapter,
    EmbeddingCache,
    FaissVectorIndex,
    FakeDeterministicEmbedder,
    HybridConfig,
    HybridRetriever,
    LexicalIndex,
    MiniLMEmbedder,
    build_contextual_chunks,
    build_naive_chunks,
)
from plumbline.security.url_validator import validate_repo_url

EvalConfigName = Literal[
    "naive",
    "lexical",
    "vector",
    "hybrid",
    "hybrid_graph",
    "hybrid_graph_code",
]
EmbedderMode = Literal["auto", "real", "fake"]

VALID_CONFIGS: tuple[EvalConfigName, ...] = (
    "naive",
    "lexical",
    "vector",
    "hybrid",
    "hybrid_graph",
    "hybrid_graph_code",
)

_CONFIG_SPEC_ROW: dict[EvalConfigName, tuple[str, str, str, str, str]] = {
    "naive": ("A. Naive baseline", "Fixed 40-line windows", "No", "MiniLM", "No"),
    "lexical": ("B. Lexical", "Symbol + context", "BM25 identifier-aware", "No", "No"),
    "vector": ("C. Vector", "Symbol + context", "No", "bge-small", "No"),
    "hybrid": ("D. Hybrid", "Symbol + context", "Yes", "bge-small (RRF)", "No"),
    "hybrid_graph": ("E. Hybrid + graph", "Symbol + context", "Yes", "bge-small", "Yes"),
    "hybrid_graph_code": (
        "F. E + code embed",
        "Symbol + context",
        "Yes",
        "unixcoder-base",
        "Yes",
    ),
}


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
    embedder_model: str | None = None
    embedder_mode: str = "none"

    def to_dict(self) -> dict[str, Any]:
        return {
            "config": self.config,
            "repo_name": self.repo_name,
            "canonical_url": self.canonical_url,
            "commit_sha": self.commit_sha,
            "split": self.split,
            "embedder_model": self.embedder_model,
            "embedder_mode": self.embedder_mode,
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


def _resolve_embedder(
    config: EvalConfigName,
    embedder_mode: EmbedderMode,
) -> tuple[EmbeddingAdapter | None, str]:
    if config == "lexical":
        return None, "none"

    has_st = importlib.util.find_spec("sentence_transformers") is not None
    use_real = embedder_mode == "real" or (embedder_mode == "auto" and has_st)

    if config == "naive":
        if use_real:
            return MiniLMEmbedder(), "real"
        return FakeDeterministicEmbedder(model_name=f"fake:{MINILM_MODEL}", dimension=128), "fake"

    if config == "hybrid_graph_code":
        if use_real:
            return CodeEmbedder(), "real"
        return (
            FakeDeterministicEmbedder(model_name=f"fake:{UNIXCODER_MODEL}", dimension=256),
            "fake",
        )

    # vector, hybrid, hybrid_graph -> bge-small-en-v1.5
    if use_real:
        return BgeSmallEmbedder(), "real"
    return (
        FakeDeterministicEmbedder(model_name=f"fake:{BGE_SMALL_MODEL}", dimension=192),
        "fake",
    )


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
    embedder_mode: EmbedderMode = "auto",
    embedding_cache: EmbeddingCache | None = None,
) -> EvalRunReport:
    """Run one retrieval configuration (A-F) over ``dataset``'s ``split`` and return metrics."""
    if config not in VALID_CONFIGS:
        raise ValueError(f"Unsupported eval config {config!r}; choose from {VALID_CONFIGS}")

    limits = scan_limits or ScanLimits()
    split_questions = dataset.by_split(split)
    answerable_questions = [q for q in split_questions if q.answerable]
    unanswerable_count = len(split_questions) - len(answerable_questions)

    embedder, resolved_mode = _resolve_embedder(config, embedder_mode)

    conn = connect(":memory:")
    try:
        apply_migrations(conn)
        store = Store(conn)

        t0 = time.perf_counter()
        report = scan_snapshot(checkout_dir, limits)
        chunks: list[ChunkSpec] = []
        lex_idx: LexicalIndex | None = None
        vec_idx: FaissVectorIndex | None = None
        rev_graph = None
        rev_id = 1

        if config == "naive":
            for af in report.allowed:
                raw = (checkout_dir / af.path).read_bytes().decode("utf-8", errors="replace")
                chunks.extend(build_naive_chunks(af.path, raw))
            assert embedder is not None  # noqa: S101
            vec_idx, _stats = FaissVectorIndex.build(chunks, embedder, cache=embedding_cache)
            chunk_count = len(chunks)
            index_time_ms = (time.perf_counter() - t0) * 1000.0
            # Warm up the embedder before timing queries so cold weight load does not skew p95.
            embedder.embed_query("warmup")

            results_by_qid: dict[str, list[RetrievedItem]] = {}
            latencies_ms: list[float] = []
            for q in answerable_questions:
                qt0 = time.perf_counter()
                vhits = vec_idx.search(q.question, embedder, limit=top_k)
                latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
                results_by_qid[q.id] = [
                    RetrievedItem(
                        path=h.path,
                        symbol=h.qualified_name,
                        start_line=h.start_line,
                        end_line=h.end_line,
                        score=h.score,
                    )
                    for h in vhits
                ]
        else:
            registry = ParserRegistry(
                [
                    PythonTreeSitterParser(),
                    TypeScriptTreeSitterParser(),
                    JavaScriptTreeSitterParser(),
                ]
            )
            parse_results, coverage = parse_snapshot(checkout_dir, report.allowed, registry)
            parsed_by_path = {r.path: r for r in parse_results}
            for af in report.allowed:
                raw = (checkout_dir / af.path).read_bytes().decode("utf-8", errors="replace")
                parsed = parsed_by_path.get(af.path)
                syms = parsed.symbols if parsed is not None else ()
                chunks.extend(build_contextual_chunks(af.path, raw, syms))

            use_lexical = config in ("lexical", "hybrid", "hybrid_graph", "hybrid_graph_code")
            use_vector = config in ("vector", "hybrid", "hybrid_graph", "hybrid_graph_code")
            use_graph = config in ("hybrid_graph", "hybrid_graph_code")

            if use_lexical:
                lex_idx = LexicalIndex(conn)
                lex_idx.index_chunks(revision_id=rev_id, chunks=chunks)
            if use_vector:
                assert embedder is not None  # noqa: S101
                vec_idx, _stats = FaissVectorIndex.build(chunks, embedder, cache=embedding_cache)
            if use_graph:
                repo_row = store.add_repository(
                    RepositoryIn(
                        canonical_url=dataset.canonical_url,
                        display_name=dataset.repo_name,
                    )
                )
                rev = store.add_revision(
                    RevisionIn(
                        repository_id=repo_row.id,
                        commit_sha=dataset.commit_sha,
                        parser_version="0.5.0",
                        config_hash=f"eval-{config}",
                    )
                )
                rev_id = rev.id
                store.save_files_atomic(
                    rev_id,
                    [
                        FileIn(
                            revision_id=rev_id,
                            path=af.path,
                            language=af.language,
                            size_bytes=af.size_bytes,
                            content_hash=af.content_hash,
                        )
                        for af in report.allowed
                    ],
                )
                edges = collect_revision_edges(parse_results, snapshot_root=checkout_dir)
                store.update_file_parse_statuses(
                    rev_id, {r.path: r.parse_status for r in parse_results}
                )
                store.set_revision_parser_coverage(rev_id, coverage)
                persist_parsed_revision(
                    store, rev_id, checkout_dir, report.allowed, parse_results, edges
                )
                rev_graph = build_revision_graph(store, rev_id)
                if lex_idx is not None and rev_id != 1:
                    lex_idx.index_chunks(revision_id=rev_id, chunks=chunks)

            chunk_count = len(chunks)
            index_time_ms = (time.perf_counter() - t0) * 1000.0
            if embedder is not None:
                embedder.embed_query("warmup")

            results_by_qid = {}
            latencies_ms = []

            if config == "lexical":
                assert lex_idx is not None  # noqa: S101
                for q in answerable_questions:
                    qt0 = time.perf_counter()
                    lhits = lex_idx.search(revision_id=rev_id, query=q.question, limit=top_k)
                    latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
                    results_by_qid[q.id] = [
                        RetrievedItem(
                            path=h.path,
                            symbol=h.qualified_name,
                            start_line=h.start_line,
                            end_line=h.end_line,
                            score=h.score,
                        )
                        for h in lhits
                    ]
            elif config == "vector":
                assert vec_idx is not None and embedder is not None  # noqa: S101
                for q in answerable_questions:
                    qt0 = time.perf_counter()
                    vhits = vec_idx.search(q.question, embedder, limit=top_k)
                    latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
                    results_by_qid[q.id] = [
                        RetrievedItem(
                            path=h.path,
                            symbol=h.qualified_name,
                            start_line=h.start_line,
                            end_line=h.end_line,
                            score=h.score,
                        )
                        for h in vhits
                    ]
            else:
                retriever = HybridRetriever(
                    revision_id=rev_id,
                    chunks=chunks,
                    lexical_index=lex_idx,
                    vector_index=vec_idx,
                    embedder=embedder,
                    graph=rev_graph,
                    config=HybridConfig(
                        enable_symbol_lookup=True,
                        enable_lexical=use_lexical,
                        enable_vector=use_vector,
                        enable_graph_expansion=use_graph,
                        graph_depth=1 if use_graph else 0,
                        token_budget=16000,
                        limit=top_k,
                    ),
                )
                for q in answerable_questions:
                    qt0 = time.perf_counter()
                    hres = retriever.retrieve(q.question, persist_trace=False)
                    latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
                    results_by_qid[q.id] = [
                        RetrievedItem(
                            path=h.path,
                            symbol=h.qualified_name,
                            start_line=h.start_line,
                            end_line=h.end_line,
                            score=h.score,
                        )
                        for h in hres.hits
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
            embedder_model=embedder.model_name if embedder is not None else None,
            embedder_mode=resolved_mode,
        )
    finally:
        conn.close()


def format_eval_markdown(report: EvalRunReport) -> str:
    """Format an ``EvalRunReport`` as a GitHub-flavored Markdown summary table."""
    embed_info = (
        f"{report.embedder_model} (`{report.embedder_mode}`)" if report.embedder_model else "none"
    )
    lines = [
        f"# Eval Results: `{report.config}` ({report.repo_name} @ `{report.commit_sha[:12]}`)",
        "",
        f"- **Split:** `{report.split}` ({report.query_count} answerable, "
        f"{report.unanswerable_count} unanswerable skipped)",
        f"- **Embedder:** {embed_info}",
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


def format_ablation_markdown(reports: Sequence[EvalRunReport]) -> str:
    """Format Configs A-F as the Spec Section 6 ablation comparison table."""
    if not reports:
        return "# Ablation Results\n\nNo configurations were executed.\n"
    first = reports[0]
    modes = sorted({r.embedder_mode for r in reports if r.embedder_mode != "none"})
    mode_note = ", ".join(modes) if modes else "none"
    header = (
        f"# Ablation Results ({first.repo_name} @ `{first.commit_sha[:12]}`, `{first.split}` split)"
    )
    lines = [
        header,
        "",
        f"- **Sample size:** {first.query_count} answerable questions "
        f"({first.unanswerable_count} unanswerable skipped)",
        f"- **Embedder mode:** `{mode_note}`",
        "",
        "| Config | Chunking | Lexical | Vector | Graph | File R@5 | File R@10 | File MRR "
        "| Index (ms) | p50 (ms) | p95 (ms) |",
        "| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for rep in reports:
        label, chunking, lex, vec, graph = _CONFIG_SPEC_ROW[rep.config]
        lines.append(
            f"| {label} | {chunking} | {lex} | {vec} | {graph} | "
            f"{rep.file_metrics.recall_at_5:.4f} | {rep.file_metrics.recall_at_10:.4f} | "
            f"{rep.file_metrics.mrr:.4f} | {rep.index_time_ms:.2f} | "
            f"{rep.p50_latency_ms:.2f} | {rep.p95_latency_ms:.2f} |"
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
    embedder_mode: EmbedderMode = "auto",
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
    emb_cache_path = (
        cache_dir or (dataset_path.parents[1] / ".cache")
    ).parent / "embeddings.sqlite"
    emb_cache = EmbeddingCache(emb_cache_path)
    try:
        report = run_eval_config(
            config,
            dataset,
            resolved_checkout,
            split=split,
            embedder_mode=embedder_mode,
            embedding_cache=emb_cache,
        )
    finally:
        emb_cache.close()
    json_path, md_path = write_eval_outputs(report, output_dir)
    return report, json_path, md_path


def run_ablation_suite(
    *,
    dataset_path: Path,
    output_dir: Path,
    split: EvalSplit = "dev",
    configs: Sequence[EvalConfigName] = VALID_CONFIGS,
    checkout_dir: Path | None = None,
    cache_dir: Path | None = None,
    offline: bool = False,
    embedder_mode: EmbedderMode = "auto",
) -> tuple[list[EvalRunReport], Path, Path, Path]:
    """Run Configs A-F, writing per-config JSONs plus combined JSON, Markdown table, and PNG."""
    dataset = load_benchmark_dataset(dataset_path)
    base_cache = cache_dir or (dataset_path.parents[1] / ".cache" / "repos")
    resolved_checkout = (
        checkout_dir
        if checkout_dir is not None
        else ensure_dataset_checkout(dataset, base_cache, offline=offline)
    )

    emb_cache = EmbeddingCache(base_cache.parent / "embeddings.sqlite")
    reports: list[EvalRunReport] = []
    try:
        for cfg in configs:
            rep = run_eval_config(
                cfg,
                dataset,
                resolved_checkout,
                split=split,
                embedder_mode=embedder_mode,
                embedding_cache=emb_cache,
            )
            write_eval_outputs(rep, output_dir)
            reports.append(rep)
    finally:
        emb_cache.close()

    output_dir.mkdir(parents=True, exist_ok=True)
    summary_json = output_dir / f"ablation_{split}.json"
    summary_md = output_dir / f"ablation_{split}.md"
    chart_png = output_dir / f"ablation_{split}.png"

    summary_json.write_text(
        json.dumps(
            {
                "repo_name": dataset.repo_name,
                "canonical_url": dataset.canonical_url,
                "commit_sha": dataset.commit_sha,
                "split": split,
                "results": [r.to_dict() for r in reports],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    summary_md.write_text(format_ablation_markdown(reports), encoding="utf-8")
    render_ablation_bar_chart(reports, chart_png)
    return reports, summary_json, summary_md, chart_png

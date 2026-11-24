"""CLI entrypoint for ``repopilot`` / ``plumbline`` commands (steps 23 & 26)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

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


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _add_common_eval_args(parser: argparse.ArgumentParser, root: Path) -> None:
    parser.add_argument(
        "--split",
        default="dev",
        choices=["dev", "test"],
        help="Benchmark split to evaluate (default: dev).",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=root / "eval" / "benchmarks" / "flask_questions.yaml",
        help="Path to benchmark YAML file.",
    )
    parser.add_argument(
        "--checkout-dir",
        type=Path,
        default=None,
        help="Optional pre-checked-out repository directory (skips cache/fetch).",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=root / "eval" / ".cache" / "repos",
        help="Directory for cached pinned repository checkouts.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=root / "eval" / "results",
        help="Directory to write result JSON, Markdown, and chart artifacts.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Do not access the network; require a cached or explicit checkout.",
    )
    parser.add_argument(
        "--embedder-mode",
        default="auto",
        choices=["auto", "real", "fake"],
        help="Embedding backend: auto (real if installed, else fake), real, or fake.",
    )


def _build_parser() -> argparse.ArgumentParser:
    root = _default_repo_root()
    parser = argparse.ArgumentParser(
        prog="repopilot",
        description="Plumbline / RepoPilot CLI for reproducible retrieval evaluation.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    eval_p = sub.add_parser("eval", help="Run one retrieval configuration over a benchmark split.")
    eval_p.add_argument(
        "--config",
        required=True,
        choices=[*VALID_CONFIGS, "all"],
        help="Retrieval configuration to evaluate (or 'all' for configs A-F).",
    )
    _add_common_eval_args(eval_p, root)

    ablation_p = sub.add_parser(
        "ablation",
        help="Run Configs A-F and write JSONs, markdown table, and bar-chart PNG.",
    )
    _add_common_eval_args(ablation_p, root)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    split: EvalSplit = args.split
    embedder_mode: EmbedderMode = args.embedder_mode

    if args.command == "ablation" or (args.command == "eval" and args.config == "all"):
        reports, summary_json, summary_md, chart_png = run_ablation_suite(
            dataset_path=args.dataset,
            output_dir=args.output_dir,
            split=split,
            checkout_dir=args.checkout_dir,
            cache_dir=args.cache_dir,
            offline=args.offline,
            embedder_mode=embedder_mode,
        )
        print(format_ablation_markdown(reports))
        print(f"Wrote {summary_json}, {summary_md}, and {chart_png}")
        return 0

    if args.command == "eval":
        config: EvalConfigName = args.config
        report, json_path, md_path = run_eval_from_paths(
            config,
            dataset_path=args.dataset,
            output_dir=args.output_dir,
            split=split,
            checkout_dir=args.checkout_dir,
            cache_dir=args.cache_dir,
            offline=args.offline,
            embedder_mode=embedder_mode,
        )
        print(format_eval_markdown(report))
        print(f"Wrote {json_path} and {md_path}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

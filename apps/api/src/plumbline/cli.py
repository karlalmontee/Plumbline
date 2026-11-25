"""CLI entrypoint for ``repopilot`` / ``plumbline`` commands (steps 23, 26, 33)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from plumbline.eval.answers import (
    ProviderMode,
    format_answer_eval_markdown,
    run_answer_eval_from_paths,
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

    ans_p = sub.add_parser(
        "eval-answers",
        help="Run InvestigatorAgent + ClaimVerifier over a split and write answers.json + rubric.",
    )
    ans_p.add_argument(
        "--split",
        default="test",
        choices=["dev", "test"],
        help="Benchmark split to evaluate (default: test).",
    )
    ans_p.add_argument(
        "--provider",
        default="auto",
        choices=["auto", "gemini", "mock"],
        help="LLM provider: auto (gemini if GEMINI_API_KEY is set, else mock), gemini, or mock.",
    )
    ans_p.add_argument(
        "--model",
        default=None,
        help="Optional LLM model override (e.g. gemini-2.5-flash).",
    )
    ans_p.add_argument(
        "--dataset",
        type=Path,
        default=root / "eval" / "benchmarks" / "flask_questions.yaml",
        help="Path to benchmark YAML file.",
    )
    ans_p.add_argument(
        "--checkout-dir",
        type=Path,
        default=None,
        help="Optional pre-checked-out repository directory (skips cache/fetch).",
    )
    ans_p.add_argument(
        "--cache-dir",
        type=Path,
        default=root / "eval" / ".cache" / "repos",
        help="Directory for cached pinned repository checkouts.",
    )
    ans_p.add_argument(
        "--output-dir",
        type=Path,
        default=root / "eval" / "results",
        help="Directory to write answers.json, answers.md, and human_rubric_answers.md.",
    )
    ans_p.add_argument(
        "--offline",
        action="store_true",
        help="Do not access the network; require a cached or explicit checkout.",
    )
    ans_p.add_argument(
        "--rubric-sample-size",
        type=int,
        default=None,
        help="Number of evaluated answers to include in the human rubric sheet (default: all).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    split: EvalSplit = args.split

    if args.command == "eval-answers":
        provider_mode: ProviderMode = args.provider
        ans_report, json_path, md_path, rubric_path = run_answer_eval_from_paths(
            dataset_path=args.dataset,
            output_dir=args.output_dir,
            split=split,
            provider_mode=provider_mode,
            model=args.model,
            checkout_dir=args.checkout_dir,
            cache_dir=args.cache_dir,
            offline=args.offline,
            rubric_sample_size=args.rubric_sample_size,
        )
        print(format_answer_eval_markdown(ans_report))
        print(f"Wrote {json_path}, {md_path}, and {rubric_path}")
        return 0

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

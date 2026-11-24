"""CLI entrypoint for ``repopilot`` / ``plumbline`` commands (step 23)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from plumbline.eval.runner import (
    VALID_CONFIGS,
    EvalConfigName,
    format_eval_markdown,
    run_eval_from_paths,
)
from plumbline.eval.schema import EvalSplit


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _build_parser() -> argparse.ArgumentParser:
    root = _default_repo_root()
    parser = argparse.ArgumentParser(
        prog="repopilot",
        description="Plumbline / RepoPilot CLI for reproducible retrieval evaluation.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    eval_p = sub.add_parser("eval", help="Run a retrieval configuration over a benchmark split.")
    eval_p.add_argument(
        "--config",
        required=True,
        choices=list(VALID_CONFIGS),
        help="Retrieval configuration to evaluate.",
    )
    eval_p.add_argument(
        "--split",
        default="dev",
        choices=["dev", "test"],
        help="Benchmark split to evaluate (default: dev).",
    )
    eval_p.add_argument(
        "--dataset",
        type=Path,
        default=root / "eval" / "benchmarks" / "flask_questions.yaml",
        help="Path to benchmark YAML file.",
    )
    eval_p.add_argument(
        "--checkout-dir",
        type=Path,
        default=None,
        help="Optional pre-checked-out repository directory (skips cache/fetch).",
    )
    eval_p.add_argument(
        "--cache-dir",
        type=Path,
        default=root / "eval" / ".cache" / "repos",
        help="Directory for cached pinned repository checkouts.",
    )
    eval_p.add_argument(
        "--output-dir",
        type=Path,
        default=root / "eval" / "results",
        help="Directory to write <config>.json and <config>.md.",
    )
    eval_p.add_argument(
        "--offline",
        action="store_true",
        help="Do not access the network; require a cached or explicit checkout.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "eval":
        config: EvalConfigName = args.config
        split: EvalSplit = args.split
        report, json_path, md_path = run_eval_from_paths(
            config,
            dataset_path=args.dataset,
            output_dir=args.output_dir,
            split=split,
            checkout_dir=args.checkout_dir,
            cache_dir=args.cache_dir,
            offline=args.offline,
        )
        print(format_eval_markdown(report))
        print(f"Wrote {json_path} and {md_path}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

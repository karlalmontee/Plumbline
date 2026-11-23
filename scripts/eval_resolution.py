#!/usr/bin/env python3
"""Run the labelled call-resolution benchmark and write eval/results/resolution.json."""

from __future__ import annotations

import argparse
from pathlib import Path

from plumbline.resolver.benchmark import format_report_table, run_resolution_benchmark


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Evaluate Plumbline call resolution accuracy.")
    parser.add_argument(
        "--labels",
        type=Path,
        default=repo_root / "eval" / "resolution" / "labels.yaml",
        help="Path to labels YAML file.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "eval" / "results" / "resolution.json",
        help="Path to write JSON results.",
    )
    args = parser.parse_args()

    report = run_resolution_benchmark(args.labels, repo_root, output_path=args.output)
    print(format_report_table(report))
    print(f"\nWrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

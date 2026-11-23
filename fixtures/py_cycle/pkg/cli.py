"""CLI entry point module."""

import argparse

from pkg.alpha import alpha_step


def run_cli() -> str:
    parser = argparse.ArgumentParser(prog="cycle-tool")
    parser.parse_args([])
    return alpha_step(1)

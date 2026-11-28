"""Run the Plumbline MCP server directly via ``python -m plumbline.mcp``."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Literal

from plumbline.mcp.server import MCPServerConfig, run_stdio_server


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m plumbline.mcp",
        description="Run the read-only Plumbline MCP server over stdio.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=Path(os.environ.get("PLUMBLINE_DB", ".plumbline/plumbline.db")),
        help="Path to the indexed Plumbline SQLite database.",
    )
    parser.add_argument(
        "--revision",
        type=int,
        default=None,
        help="Optional default revision ID (defaults to latest ready revision).",
    )
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=None,
        help="Optional local snapshot root for exact source-line verification.",
    )
    parser.add_argument(
        "--provider",
        choices=["auto", "gemini", "mock"],
        default="auto",
        help="LLM provider for the 'ask' tool (default: auto).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Optional Gemini model override for the 'ask' tool.",
    )
    args = parser.parse_args()
    provider_mode: Literal["auto", "gemini", "mock"] = args.provider
    run_stdio_server(
        MCPServerConfig(
            db_path=args.db,
            revision_id=args.revision,
            snapshot_root=args.snapshot,
            provider_mode=provider_mode,
            model=args.model,
        )
    )


if __name__ == "__main__":
    main()

"""Tests for the read-only Plumbline MCP server: schemas, calls, and read-only checks (step 47)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client
from mcp.types import TextContent

from plumbline.cli import main as cli_main
from plumbline.mcp import MCP_TOOL_NAMES, MCPServerConfig, build_mcp_server
from plumbline.mcp.server import _open_readonly_store

REPO_ROOT = Path(__file__).resolve().parents[3]
PY_BASIC_FIXTURE = REPO_ROOT / "fixtures" / "py_basic"


def _index_py_basic(tmp_path: Path) -> Path:
    db_path = tmp_path / "plumbline.db"
    rc = cli_main(["index", str(PY_BASIC_FIXTURE), "--db", str(db_path)])
    assert rc == 0
    return db_path


def _extract_json_payload(result: Any) -> dict[str, Any]:
    assert not result.is_error, f"MCP tool returned error: {result.content}"
    texts = [block.text for block in result.content if isinstance(block, TextContent)]
    assert texts, f"Expected text content in MCP tool result, got {result.content!r}"
    parsed = json.loads(texts[0])
    assert isinstance(parsed, dict)
    return parsed


def test_mcp_tool_schemas_and_read_only_annotations(tmp_path: Path) -> None:
    db_path = _index_py_basic(tmp_path)
    server = build_mcp_server(
        MCPServerConfig(
            db_path=db_path,
            snapshot_root=PY_BASIC_FIXTURE,
            provider_mode="mock",
        )
    )

    async def _run() -> None:
        async with Client(server) as client:
            tools_res = await client.list_tools()
            tools_by_name = {t.name: t for t in tools_res.tools}

            # Exact 4 read-only tools exposed; no mutation/indexing tools
            assert set(tools_by_name.keys()) == set(MCP_TOOL_NAMES)

            for name, tool in tools_by_name.items():
                assert tool.input_schema.get("type") == "object", f"{name} missing object schema"
                assert tool.annotations is not None, f"{name} missing ToolAnnotations"
                assert tool.annotations.read_only_hint is True, f"{name} must be readOnlyHint=True"
                assert tool.annotations.destructive_hint is False, (
                    f"{name} must be destructiveHint=False"
                )

            # Verify required/optional fields in each tool's input schema
            search_schema = tools_by_name["search_symbol"].input_schema
            assert "query" in search_schema.get("properties", {})
            assert "query" in search_schema.get("required", [])

            callers_schema = tools_by_name["get_callers"].input_schema
            assert {"symbol_id", "symbol", "revision_id"}.issubset(
                callers_schema.get("properties", {}).keys()
            )

            impact_schema = tools_by_name["impact"].input_schema
            assert {"symbol", "symbol_id", "path", "depth", "revision_id"}.issubset(
                impact_schema.get("properties", {}).keys()
            )

            ask_schema = tools_by_name["ask"].input_schema
            assert "question" in ask_schema.get("properties", {})
            assert "question" in ask_schema.get("required", [])

    anyio.run(_run)


def test_mcp_client_calls_all_four_tools_and_preserves_readonly_db(tmp_path: Path) -> None:
    db_path = _index_py_basic(tmp_path)
    db_hash_before = hashlib.sha256(db_path.read_bytes()).hexdigest()

    server = build_mcp_server(
        MCPServerConfig(
            db_path=db_path,
            snapshot_root=PY_BASIC_FIXTURE,
            provider_mode="mock",
        )
    )

    async def _run() -> None:
        async with Client(server) as client:
            # 1. search_symbol
            search_res = await client.call_tool("search_symbol", {"query": "AuthService.login"})
            search_data = _extract_json_payload(search_res)
            assert search_data["revision_id"] == 1
            assert len(search_data["commit_sha"]) == 40
            assert search_data["results"]
            assert any(r["path"] == "pkg/service.py" for r in search_data["results"])

            # 2. get_callers (by qualified symbol name)
            callers_res = await client.call_tool("get_callers", {"symbol": "pkg.utils.outer.inner"})
            callers_data = _extract_json_payload(callers_res)
            assert callers_data["symbol_id"] >= 1
            assert callers_data["callers"]
            assert any(
                c["qualified_name"] == "pkg.utils.outer" and c["edge_type"] == "CALLS"
                for c in callers_data["callers"]
            )

            # 2b. get_callers (by numeric symbol_id)
            callers_by_id_res = await client.call_tool(
                "get_callers", {"symbol_id": callers_data["symbol_id"]}
            )
            callers_by_id_data = _extract_json_payload(callers_by_id_res)
            assert len(callers_by_id_data["callers"]) == len(callers_data["callers"])

            # 3. impact
            impact_res = await client.call_tool(
                "impact", {"symbol": "pkg.utils.outer.inner", "depth": 2}
            )
            impact_data = _extract_json_payload(impact_res)
            assert impact_data["target"] == "pkg.utils.outer.inner"
            assert impact_data["tier_counts"]["direct_reference"] >= 1
            assert "Static analysis cannot guarantee completeness" in impact_data["caveat"]
            assert set(impact_data["tiers"].keys()) == {
                "direct_reference",
                "import_dependency",
                "type_relation",
                "heuristic_reference",
                "historical_co_change",
            }

            # 4. ask (deterministic offline mock provider exercising real toolbox + ClaimVerifier)
            ask_res = await client.call_tool(
                "ask", {"question": "How does AuthService.login work?"}
            )
            ask_data = _extract_json_payload(ask_res)
            assert ask_data["revision_id"] == 1
            assert ask_data["tool_calls_used"] >= 1
            assert ask_data["claims"]
            assert any(c["status"] == "verified" for c in ask_data["claims"])

    anyio.run(_run)

    # Strictly read-only: database file bytes are completely unchanged after all 4 tool calls
    db_hash_after = hashlib.sha256(db_path.read_bytes()).hexdigest()
    assert db_hash_after == db_hash_before


def test_readonly_store_blocks_sql_mutations(tmp_path: Path) -> None:
    db_path = _index_py_basic(tmp_path)
    with _open_readonly_store(db_path) as store, pytest.raises(sqlite3.OperationalError):
        store.conn.execute("DELETE FROM files")

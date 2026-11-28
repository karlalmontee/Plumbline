"""Read-only MCP server exposing search_symbol, get_callers, impact, and ask (step 47).

Uses the official Python MCP SDK (``mcp.server.mcpserver.MCPServer``). Every tool opens the
indexed SQLite database in strict read-only mode (``?mode=ro`` + ``PRAGMA query_only = ON``)
so MCP queries can never mutate the indexed database or repository files.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from plumbline.agent import InvestigatorAgent, InvestigatorConfig, InvestigatorToolbox
from plumbline.db.connection import connect
from plumbline.db.models import Revision
from plumbline.db.store import NotFoundError, Store
from plumbline.eval.answers import build_offline_mock_provider
from plumbline.graph import ImpactTier, analyze_impact, build_revision_graph
from plumbline.llm import GeminiLLMProvider, LLMProvider, LLMProviderError
from plumbline.search import ChunkSpec, HybridConfig, HybridRetriever, LexicalIndex
from plumbline.security.secrets import install_secret_log_filter, redact
from plumbline.verifier import ClaimVerifier

ProviderMode = Literal["auto", "gemini", "mock"]

MCP_TOOL_NAMES: tuple[str, ...] = (
    "search_symbol",
    "get_callers",
    "impact",
    "ask",
)

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

_ASK_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)


@dataclass(frozen=True, slots=True)
class MCPServerConfig:
    """Configuration for a read-only Plumbline MCP server."""

    db_path: Path
    revision_id: int | None = None
    snapshot_root: Path | None = None
    provider_mode: ProviderMode = "auto"
    model: str | None = None


class _ReadOnlyTraceStore(Store):
    """Store proxy that delegates all reads to a read-only Store and drops trace writes.

    ``InvestigatorAgent`` records tool steps via ``store.add_tool_call``; keeping those
    writes in memory guarantees the on-disk SQLite database remains strictly read-only.
    """

    def add_tool_call(
        self,
        investigation_id: str,
        revision_id: int,
        step_index: int,
        tool_name: str,
        arguments: Mapping[str, Any],
        summary: str,
        latency_ms: float,
    ) -> int:
        return step_index


@contextmanager
def _open_readonly_store(db_path: Path) -> Iterator[Store]:
    resolved = db_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(
            f"Plumbline database not found at {resolved}. Run 'repopilot index <target>' first."
        )
    uri = f"file:{resolved.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    try:
        yield _ReadOnlyTraceStore(conn)
    finally:
        conn.close()


def _resolve_revision(store: Store, revision_id: int | None) -> Revision:
    if revision_id is not None:
        return store.get_revision(revision_id)
    row = store.conn.execute(
        "SELECT id FROM revisions WHERE status = 'ready' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise NotFoundError(
            "No indexed ready revision found in database. Run 'repopilot index <target>' first."
        )
    return store.get_revision(int(row["id"]))


def _build_chunks_from_store(store: Store, revision_id: int) -> list[ChunkSpec]:
    files_by_id = {f.id: f.path for f in store.list_files(revision_id) if f.skip_reason is None}
    syms_by_id = {s.id: s for s in store.list_symbols(revision_id)}
    out: list[ChunkSpec] = []
    for chunk in store.list_chunks(revision_id):
        path = files_by_id.get(chunk.file_id)
        if path is None:
            continue
        sym = syms_by_id.get(chunk.symbol_id) if chunk.symbol_id is not None else None
        out.append(
            ChunkSpec(
                path=path,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                header=chunk.header,
                text=chunk.text,
                chunk_hash=chunk.chunk_hash,
                symbol_name=sym.name if sym is not None else None,
                qualified_name=sym.qualified_name if sym is not None else None,
                symbol_kind=sym.kind if sym is not None else None,
                signature=sym.signature if sym is not None else None,
                docstring=sym.docstring if sym is not None else None,
            )
        )
    return out


def _build_toolbox_and_graph(
    store: Store,
    revision_id: int,
    snapshot_root: Path | None,
) -> tuple[InvestigatorToolbox, sqlite3.Connection]:
    """Build an in-memory LexicalIndex + HybridRetriever + InvestigatorToolbox (zero DB writes)."""
    chunks = _build_chunks_from_store(store, revision_id)
    mem_conn = connect(":memory:")
    lex_index = LexicalIndex(mem_conn)
    lex_index.index_chunks(revision_id, chunks)
    rev_graph = build_revision_graph(store, revision_id)
    retriever = HybridRetriever(
        revision_id=revision_id,
        chunks=chunks,
        lexical_index=lex_index,
        graph=rev_graph,
        store=store,
        config=HybridConfig(enable_vector=False, enable_graph_expansion=True),
    )
    snap = snapshot_root.resolve() if snapshot_root is not None and snapshot_root.is_dir() else None
    toolbox = InvestigatorToolbox(
        store,
        revision_id,
        retriever=retriever,
        graph=rev_graph,
        snapshot_root=snap,
    )
    return toolbox, mem_conn


def build_mcp_server(
    config: MCPServerConfig,
    *,
    llm_provider: LLMProvider | None = None,
) -> MCPServer:
    """Create a read-only ``MCPServer`` exposing Plumbline codebase query tools."""
    install_secret_log_filter()
    mcp = MCPServer(
        name="plumbline",
        instructions=(
            "Read-only codebase architecture investigator pinned to an indexed commit SHA. "
            "Use search_symbol, get_callers, impact, and ask to inspect symbols, call graphs, "
            "change blast radius, and verified architectural answers."
        ),
    )

    @mcp.tool(
        name="search_symbol",
        description=(
            "Search indexed symbols and chunks in the pinned repository revision. "
            "Returns ranked hits with symbol_id, qualified_name, file path, and line span."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def search_symbol(
        query: str,
        revision_id: int | None = None,
        limit: int = 10,
    ) -> str:
        """Search indexed symbols by identifier or natural-language query."""
        clamped_limit = max(1, min(limit, 25))
        with _open_readonly_store(config.db_path) as store:
            rev = _resolve_revision(store, revision_id or config.revision_id)
            toolbox, mem_conn = _build_toolbox_and_graph(store, rev.id, config.snapshot_root)
            try:
                res = toolbox.execute("search_symbol", {"query": query})
            finally:
                mem_conn.close()
            if not res.ok:
                raise ValueError(res.payload.get("error", "search_symbol failed"))
            results = list(res.payload.get("results", []))[:clamped_limit]
            payload = {
                "revision_id": rev.id,
                "commit_sha": rev.commit_sha,
                "query": query,
                "results": results,
            }
            return redact(json.dumps(payload, indent=2))

    @mcp.tool(
        name="get_callers",
        description=(
            "Return direct callers and references targeting a symbol (depth 1) with edge origin, "
            "resolution method, confidence, and evidence span. "
            "Provide symbol_id or qualified symbol."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def get_callers(
        symbol_id: int | None = None,
        symbol: str | None = None,
        revision_id: int | None = None,
    ) -> str:
        """Return reverse CALLS/REFERENCES/ROUTES_TO edges targeting a symbol."""
        if symbol_id is None and (symbol is None or not symbol.strip()):
            raise ValueError("Provide either 'symbol_id' or 'symbol'.")

        with _open_readonly_store(config.db_path) as store:
            rev = _resolve_revision(store, revision_id or config.revision_id)
            toolbox, mem_conn = _build_toolbox_and_graph(store, rev.id, config.snapshot_root)
            try:
                target_id = symbol_id
                if target_id is None and symbol is not None:
                    rev_graph = build_revision_graph(store, rev.id)
                    ids = rev_graph.symbol_ids_for(symbol.strip())
                    if not ids:
                        raise ValueError(f"Symbol {symbol!r} not found in revision {rev.id}.")
                    target_id = ids[0]
                assert target_id is not None  # noqa: S101 - validated above
                res = toolbox.execute("get_callers", {"symbol_id": target_id})
            finally:
                mem_conn.close()
            if not res.ok:
                raise ValueError(res.payload.get("error", "get_callers failed"))
            payload = {
                "revision_id": rev.id,
                "commit_sha": rev.commit_sha,
                "symbol_id": target_id,
                "callers": res.payload.get("callers", []),
            }
            return redact(json.dumps(payload, indent=2))

    @mcp.tool(
        name="impact",
        description=(
            "Run 5-tier change-impact analysis (direct_reference, import_dependency, "
            "type_relation, heuristic_reference, historical_co_change) for a symbol or file path."
        ),
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def impact(
        symbol: str | None = None,
        symbol_id: int | None = None,
        path: str | None = None,
        depth: int = 2,
        revision_id: int | None = None,
    ) -> str:
        """Compute tiered blast radius for a symbol or file in the indexed revision."""
        if symbol is None and symbol_id is None and path is None:
            raise ValueError("Provide at least one of 'symbol', 'symbol_id', or 'path'.")
        clamped_depth = max(1, min(depth, 6))

        with _open_readonly_store(config.db_path) as store:
            rev = _resolve_revision(store, revision_id or config.revision_id)
            report = analyze_impact(
                store,
                rev.id,
                symbol_id=symbol_id,
                qualified_name=symbol,
                file_path=path,
                max_depth=clamped_depth,
            )
            tier_order = (
                ImpactTier.DIRECT_REFERENCE,
                ImpactTier.IMPORT_DEPENDENCY,
                ImpactTier.TYPE_RELATION,
                ImpactTier.HEURISTIC_REFERENCE,
                ImpactTier.HISTORICAL_CO_CHANGE,
            )
            payload = {
                "revision_id": report.revision_id,
                "commit_sha": report.commit_sha,
                "target_type": report.target_type,
                "target": report.target,
                "max_depth": report.max_depth,
                "cycles_encountered": report.cycles_encountered,
                "caveat": (
                    "Static analysis cannot guarantee completeness for dynamic dispatch, "
                    "reflection, or runtime plugins."
                ),
                "tier_counts": report.tier_counts(),
                "tiers": {
                    tier.value: {
                        "label": report.tiers[tier].label,
                        "description": report.tiers[tier].description,
                        "items": [
                            {
                                "depth": item.depth,
                                "path": item.path,
                                "symbol": item.symbol,
                                "symbol_id": item.symbol_id,
                                "edge_type": item.edge_type.value,
                                "origin": item.origin.value,
                                "resolution_method": (
                                    item.resolution_method.value
                                    if item.resolution_method is not None
                                    else None
                                ),
                                "confidence": item.confidence,
                                "via_symbol": item.via_symbol,
                                "evidence_path": item.evidence_path,
                                "evidence_start": item.evidence_start,
                                "evidence_end": item.evidence_end,
                                "note": item.note,
                            }
                            for item in report.tiers[tier].items
                        ],
                    }
                    for tier in tier_order
                },
            }
            return redact(json.dumps(payload, indent=2))

    @mcp.tool(
        name="ask",
        description=(
            "Investigate an architecture question against the indexed repository using "
            "InvestigatorAgent and verify every claim and citation with ClaimVerifier."
        ),
        annotations=_ASK_ANNOTATIONS,
    )
    def ask(
        question: str,
        revision_id: int | None = None,
    ) -> str:
        """Ask a natural-language architecture question and return verified claims."""
        if not question.strip():
            raise ValueError("Argument 'question' must be a non-empty string.")

        with _open_readonly_store(config.db_path) as store:
            rev = _resolve_revision(store, revision_id or config.revision_id)

            active_provider: LLMProvider
            if llm_provider is not None:
                active_provider = llm_provider
            elif config.provider_mode == "mock":
                active_provider = build_offline_mock_provider(rev.commit_sha)
            else:
                try:
                    active_provider = (
                        GeminiLLMProvider(model=config.model)
                        if config.model
                        else GeminiLLMProvider()
                    )
                except LLMProviderError as exc:
                    raise ValueError(
                        "LLM provider is not configured (set GEMINI_API_KEY, "
                        "or start the MCP server with --provider mock for offline mode)."
                    ) from exc

            toolbox, mem_conn = _build_toolbox_and_graph(store, rev.id, config.snapshot_root)
            rev_graph = build_revision_graph(store, rev.id)
            snap = (
                config.snapshot_root.resolve()
                if config.snapshot_root is not None and config.snapshot_root.is_dir()
                else None
            )
            try:
                agent = InvestigatorAgent(
                    active_provider, toolbox, store, config=InvestigatorConfig()
                )
                inv = agent.investigate(question)
                verifier = ClaimVerifier(store, rev.id, graph=rev_graph, snapshot_root=snap)
                verified = verifier.verify_answer(inv.answer)
            finally:
                mem_conn.close()

            payload = {
                "revision_id": rev.id,
                "commit_sha": rev.commit_sha,
                "question": question,
                "investigation_id": inv.investigation_id,
                "model": active_provider.model_name,
                "status": inv.status,
                "answer_summary": verified.answer_summary,
                "claims": [
                    {
                        "id": vc.claim.id,
                        "text": vc.claim.text,
                        "kind": vc.claim.kind.value,
                        "status": vc.status,
                        "reason": vc.reason,
                        "failures": list(vc.failures),
                        "citations": [
                            {
                                "revision": cit.citation.revision,
                                "path": cit.citation.path,
                                "start_line": cit.citation.start_line,
                                "end_line": cit.citation.end_line,
                                "symbol": cit.citation.symbol,
                                "valid": cit.valid,
                            }
                            for cit in vc.citations
                        ],
                    }
                    for vc in verified.claims
                ],
                "searched": list(verified.searched),
                "status_counts": verified.status_counts,
                "tool_calls_used": inv.tool_calls_used,
                "tokens_used": inv.tokens_used,
                "missing_note": inv.missing_note,
            }
            return redact(json.dumps(payload, indent=2))

    return mcp


def run_stdio_server(config: MCPServerConfig) -> None:
    """Start the Plumbline MCP server over stdio transport."""
    server = build_mcp_server(config)
    server.run(transport="stdio")

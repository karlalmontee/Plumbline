"""Deterministic, read-only investigator tools bound to one pinned revision (spec §7, step 30).

Every tool result is redacted via ``plumbline.security.secrets.redact`` and wrapped in
``<untrusted_repo_data>`` tags before returning to the LLM.
"""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plumbline.db.models import EdgeType
from plumbline.db.store import Store
from plumbline.graph.builder import RevisionGraph
from plumbline.llm.prompts import wrap_untrusted_data
from plumbline.llm.provider import ToolDefinition
from plumbline.search.hybrid import HybridRetriever
from plumbline.security.secrets import redact

MAX_SEARCH_RESULTS = 10
MAX_READ_SPAN_LINES = 120
MAX_EXPAND_DEPTH = 2
DEFAULT_EXPAND_NODE_CAP = 30

_CALLER_EDGE_TYPES: frozenset[EdgeType] = frozenset(
    {EdgeType.CALLS, EdgeType.REFERENCES, EdgeType.ROUTES_TO}
)


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    """Outcome of executing one read-only investigator tool."""

    tool_name: str
    arguments: dict[str, Any]
    payload: dict[str, Any]
    wrapped_output: str
    summary: str
    latency_ms: float
    ok: bool


class InvestigatorToolbox:
    """Read-only, revision-pinned tools for the agentic investigator."""

    def __init__(
        self,
        store: Store,
        revision_id: int,
        *,
        retriever: HybridRetriever,
        graph: RevisionGraph,
        snapshot_root: Path | None = None,
        expand_node_cap: int = DEFAULT_EXPAND_NODE_CAP,
    ) -> None:
        self._store = store
        self._revision_id = revision_id
        self._rev = store.get_revision(revision_id)
        self._retriever = retriever
        self._graph = graph
        self._snapshot_root = snapshot_root.resolve() if snapshot_root is not None else None
        self._expand_node_cap = expand_node_cap

        indexed_files = [f for f in store.list_files(revision_id) if f.skip_reason is None]
        self._indexed_files_by_path = {f.path: f for f in indexed_files}
        self._indexed_files_by_id = {f.id: f for f in indexed_files}
        self._symbols_by_id = {s.id: s for s in store.list_symbols(revision_id)}

    @property
    def commit_sha(self) -> str:
        return self._rev.commit_sha

    @property
    def revision_id(self) -> int:
        return self._revision_id

    @staticmethod
    def tool_definitions() -> tuple[ToolDefinition, ...]:
        """Return JSON-schema definitions for the 5 Spec Section 7 investigator tools."""
        return (
            ToolDefinition(
                name="search_symbol",
                description="Hybrid search over indexed symbols; returns up to 10 ranked hits.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Identifier or question query."}
                    },
                    "required": ["query"],
                },
            ),
            ToolDefinition(
                name="get_callers",
                description="Return reverse CALLS/REFERENCES edges targeting symbol_id (depth 1).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "symbol_id": {"type": "integer", "description": "Target symbol ID."}
                    },
                    "required": ["symbol_id"],
                },
            ),
            ToolDefinition(
                name="get_callees",
                description="Return forward structural edges from symbol_id with confidence.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "symbol_id": {"type": "integer", "description": "Source symbol ID."}
                    },
                    "required": ["symbol_id"],
                },
            ),
            ToolDefinition(
                name="read_span",
                description="Read redacted source lines (max 120 lines) from an indexed file.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative POSIX file path."},
                        "start": {"type": "integer", "description": "1-based inclusive start."},
                        "end": {"type": "integer", "description": "1-based inclusive end."},
                    },
                    "required": ["path", "start", "end"],
                },
            ),
            ToolDefinition(
                name="expand_graph",
                description="Expand structural graph neighbourhood of symbol_id (depth <= 2).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "symbol_id": {"type": "integer", "description": "Seed symbol ID."},
                        "depth": {
                            "type": "integer",
                            "description": "Traversal depth (1 or 2, default 1).",
                        },
                    },
                    "required": ["symbol_id"],
                },
            ),
        )

    def _require_int(self, args: Mapping[str, Any], key: str) -> int:
        val = args.get(key)
        if isinstance(val, bool) or not isinstance(val, int):
            raise ValueError(f"Argument {key!r} must be an integer.")
        return val

    def _require_str(self, args: Mapping[str, Any], key: str) -> str:
        val = args.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"Argument {key!r} must be a non-empty string.")
        return val.strip()

    def _search_symbol(self, args: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
        query = self._require_str(args, "query")
        res = self._retriever.retrieve(query, persist_trace=False)
        hits = res.hits[:MAX_SEARCH_RESULTS]
        items: list[dict[str, Any]] = []
        for h in hits:
            sym_ids = self._graph.symbol_ids_for(h.qualified_name) if h.qualified_name else ()
            items.append(
                {
                    "symbol_id": sym_ids[0] if sym_ids else None,
                    "qualified_name": h.qualified_name,
                    "path": h.path,
                    "start_line": h.start_line,
                    "end_line": h.end_line,
                    "score": h.score,
                    "reasons": list(h.reasons),
                    "reason_detail": h.reason_detail,
                }
            )
        payload = {"revision": self.commit_sha, "query": query, "results": items}
        return payload, f"search_symbol({query!r}) -> {len(items)} hits"

    def _get_callers(self, args: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
        symbol_id = self._require_int(args, "symbol_id")
        if symbol_id not in self._symbols_by_id:
            raise ValueError(f"symbol_id {symbol_id} not found in revision {self._revision_id}.")
        sg = self._graph.symbol_graph
        callers: list[dict[str, Any]] = []
        if symbol_id in sg:
            for u, _v, data in sg.in_edges(symbol_id, data=True):
                etype = data.get("edge_type")
                if etype not in _CALLER_EDGE_TYPES:
                    continue
                node = sg.nodes.get(u, {})
                callers.append(
                    {
                        "symbol_id": u,
                        "qualified_name": node.get("qualified_name"),
                        "path": node.get("file_path"),
                        "edge_type": etype.value,
                        "origin": data["origin"].value if data.get("origin") else None,
                        "resolution_method": (
                            data["resolution_method"].value
                            if data.get("resolution_method")
                            else None
                        ),
                        "confidence": data.get("confidence"),
                        "evidence_path": data.get("evidence_path"),
                        "evidence_start": data.get("evidence_start"),
                        "evidence_end": data.get("evidence_end"),
                    }
                )
        payload = {"revision": self.commit_sha, "symbol_id": symbol_id, "callers": callers}
        return payload, f"get_callers({symbol_id}) -> {len(callers)} callers"

    def _get_callees(self, args: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
        symbol_id = self._require_int(args, "symbol_id")
        if symbol_id not in self._symbols_by_id:
            raise ValueError(f"symbol_id {symbol_id} not found in revision {self._revision_id}.")
        sg = self._graph.symbol_graph
        callees: list[dict[str, Any]] = []
        if symbol_id in sg:
            for _u, v, data in sg.out_edges(symbol_id, data=True):
                etype = data.get("edge_type")
                node = sg.nodes.get(v, {})
                callees.append(
                    {
                        "symbol_id": v,
                        "qualified_name": node.get("qualified_name"),
                        "path": node.get("file_path"),
                        "edge_type": etype.value if etype is not None else None,
                        "origin": data["origin"].value if data.get("origin") else None,
                        "resolution_method": (
                            data["resolution_method"].value
                            if data.get("resolution_method")
                            else None
                        ),
                        "confidence": data.get("confidence"),
                        "evidence_path": data.get("evidence_path"),
                        "evidence_start": data.get("evidence_start"),
                        "evidence_end": data.get("evidence_end"),
                    }
                )
        payload = {"revision": self.commit_sha, "symbol_id": symbol_id, "callees": callees}
        return payload, f"get_callees({symbol_id}) -> {len(callees)} callees"

    def _read_indexed_file_lines(self, rel_path: str) -> list[str]:
        if self._snapshot_root is not None:
            candidate = (self._snapshot_root / rel_path).resolve()
            if not candidate.is_relative_to(self._snapshot_root) or not candidate.is_file():
                raise ValueError(f"Indexed file {rel_path!r} is unavailable in snapshot.")
            raw = candidate.read_bytes().decode("utf-8", errors="replace")
            return redact(raw).splitlines()

        # Fallback: reconstruct lines from persisted redacted chunks when snapshot is absent.
        file_row = self._indexed_files_by_path[rel_path]
        chunks = [c for c in self._store.list_chunks(self._revision_id) if c.file_id == file_row.id]
        if not chunks:
            raise ValueError(f"No stored source chunks available for {rel_path!r}.")
        max_line = max(c.end_line for c in chunks)
        buf = [""] * max_line
        for chunk in chunks:
            chunk_lines = redact(chunk.text).splitlines()
            for offset, text_line in enumerate(chunk_lines):
                idx = chunk.start_line - 1 + offset
                if 0 <= idx < max_line:
                    buf[idx] = text_line
        return buf

    def _read_span(self, args: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
        rel_path = self._require_str(args, "path")
        start = self._require_int(args, "start")
        end = self._require_int(args, "end")

        if rel_path.startswith("/") or "\\" in rel_path or ".." in rel_path.split("/"):
            raise ValueError("path must be a relative POSIX path without '..' segments.")
        if rel_path not in self._indexed_files_by_path:
            raise ValueError(
                f"path {rel_path!r} is not in the indexed file set for revision "
                f"{self._revision_id}."
            )
        if start < 1 or end < start:
            raise ValueError(f"Invalid line span {start}..{end} (requires 1 <= start <= end).")
        if (end - start + 1) > MAX_READ_SPAN_LINES:
            raise ValueError(
                f"Requested span of {end - start + 1} lines exceeds max {MAX_READ_SPAN_LINES}."
            )

        lines = self._read_indexed_file_lines(rel_path)
        clamped_end = min(end, len(lines))
        numbered = [
            f"{lineno}: {lines[lineno - 1]}"
            for lineno in range(start, clamped_end + 1)
            if 1 <= lineno <= len(lines)
        ]
        payload = {
            "revision": self.commit_sha,
            "path": rel_path,
            "start_line": start,
            "end_line": clamped_end,
            "total_lines": len(lines),
            "content": "\n".join(numbered),
        }
        return payload, f"read_span({rel_path}:{start}-{clamped_end}) -> {len(numbered)} lines"

    def _expand_graph(self, args: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
        symbol_id = self._require_int(args, "symbol_id")
        depth = self._require_int(args, "depth") if "depth" in args else 1
        if depth < 1 or depth > MAX_EXPAND_DEPTH:
            raise ValueError(f"depth must be between 1 and {MAX_EXPAND_DEPTH}.")
        if symbol_id not in self._symbols_by_id:
            raise ValueError(f"symbol_id {symbol_id} not found in revision {self._revision_id}.")

        sg = self._graph.symbol_graph
        visited: set[int] = {symbol_id}
        queue: deque[tuple[int, int]] = deque([(symbol_id, 0)])
        nodes_out: list[dict[str, Any]] = []
        edges_out: list[dict[str, Any]] = []

        if symbol_id in sg:
            while queue and len(visited) <= self._expand_node_cap:
                cur, cur_depth = queue.popleft()
                node_data = sg.nodes.get(cur, {})
                nodes_out.append(
                    {
                        "symbol_id": cur,
                        "qualified_name": node_data.get("qualified_name"),
                        "path": node_data.get("file_path"),
                        "kind": node_data["kind"].value if node_data.get("kind") else None,
                    }
                )
                if cur_depth >= depth:
                    continue
                for _u, v, data in sg.out_edges(cur, data=True):
                    etype = data.get("edge_type")
                    edges_out.append(
                        {
                            "source": cur,
                            "target": v,
                            "edge_type": etype.value if etype is not None else None,
                            "origin": data["origin"].value if data.get("origin") else None,
                            "confidence": data.get("confidence"),
                        }
                    )
                    if v not in visited and len(visited) < self._expand_node_cap:
                        visited.add(v)
                        queue.append((v, cur_depth + 1))
                for u, _v, data in sg.in_edges(cur, data=True):
                    etype = data.get("edge_type")
                    edges_out.append(
                        {
                            "source": u,
                            "target": cur,
                            "edge_type": etype.value if etype is not None else None,
                            "origin": data["origin"].value if data.get("origin") else None,
                            "confidence": data.get("confidence"),
                        }
                    )
                    if u not in visited and len(visited) < self._expand_node_cap:
                        visited.add(u)
                        queue.append((u, cur_depth + 1))

        payload = {
            "revision": self.commit_sha,
            "seed_symbol_id": symbol_id,
            "depth": depth,
            "node_cap": self._expand_node_cap,
            "nodes": nodes_out,
            "edges": edges_out,
        }
        return (
            payload,
            f"expand_graph({symbol_id}, depth={depth}) -> {len(nodes_out)} nodes, "
            f"{len(edges_out)} edges",
        )

    def execute(self, tool_name: str, arguments: Mapping[str, Any]) -> ToolExecutionResult:
        """Validate arguments, execute ``tool_name``, redact output, and wrap as untrusted data."""
        t0 = time.perf_counter()
        args_dict = dict(arguments)
        try:
            if tool_name == "search_symbol":
                payload, summary = self._search_symbol(args_dict)
            elif tool_name == "get_callers":
                payload, summary = self._get_callers(args_dict)
            elif tool_name == "get_callees":
                payload, summary = self._get_callees(args_dict)
            elif tool_name == "read_span":
                payload, summary = self._read_span(args_dict)
            elif tool_name == "expand_graph":
                payload, summary = self._expand_graph(args_dict)
            else:
                raise ValueError(f"Unknown tool: {tool_name!r}")
            ok = True
        except ValueError as exc:
            payload = {"error": str(exc)}
            summary = f"{tool_name} rejected: {exc}"
            ok = False

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        safe_args: dict[str, Any] = json.loads(redact(json.dumps(args_dict, sort_keys=True)))
        safe_json = redact(json.dumps(payload, sort_keys=True))
        wrapped = wrap_untrusted_data(f"tool:{tool_name}", safe_json)
        return ToolExecutionResult(
            tool_name=tool_name,
            arguments=safe_args,
            payload=payload,
            wrapped_output=wrapped,
            summary=redact(summary),
            latency_ms=latency_ms,
            ok=ok,
        )

"""Tests for investigator tools, guardrails, bounded loop, trace persistence, and abstention."""

from __future__ import annotations

import json
from pathlib import Path

from plumbline.agent import (
    InvestigatorAgent,
    InvestigatorConfig,
    InvestigatorToolbox,
)
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn
from plumbline.db.store import Store
from plumbline.graph import build_revision_graph
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.llm import (
    ClaimKind,
    LLMResponse,
    MockLLMProvider,
    ToolCallRequest,
)
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot
from plumbline.search import (
    ChunkSpec,
    FaissVectorIndex,
    FakeDeterministicEmbedder,
    HybridRetriever,
    LexicalIndex,
    build_contextual_chunks,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
PY_BASIC_ROOT = REPO_ROOT / "fixtures" / "py_basic"
PINNED_SHA = "e" * 40


def _build_toolbox_for_dir(root: Path) -> tuple[Store, int, InvestigatorToolbox]:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)

    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/agent", display_name="owner/agent")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha=PINNED_SHA,
            parser_version="0.6.0",
            config_hash="cfg-agent",
        )
    )
    report = scan_snapshot(root, ScanLimits())
    file_ins = [
        FileIn(
            revision_id=rev.id,
            path=af.path,
            language=af.language,
            size_bytes=af.size_bytes,
            content_hash=af.content_hash,
        )
        for af in report.allowed
    ] + [
        FileIn(
            revision_id=rev.id,
            path=sf.path,
            language=None,
            size_bytes=0,
            skip_reason=sf.reason,
        )
        for sf in report.skipped
    ]
    store.save_files_atomic(rev.id, file_ins)

    registry = ParserRegistry([PythonTreeSitterParser()])
    results, coverage = parse_snapshot(root, report.allowed, registry)
    edges = collect_revision_edges(results)
    store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in results})
    store.set_revision_parser_coverage(rev.id, coverage)
    persist_parsed_revision(store, rev.id, root, report.allowed, results, edges)

    parsed_by_path = {r.path: r for r in results}
    chunks: list[ChunkSpec] = []
    for af in report.allowed:
        raw = (root / af.path).read_bytes().decode("utf-8", errors="replace")
        parsed = parsed_by_path.get(af.path)
        syms = parsed.symbols if parsed is not None else ()
        chunks.extend(build_contextual_chunks(af.path, raw, syms))

    lex = LexicalIndex(conn)
    lex.index_chunks(rev.id, chunks)
    embedder = FakeDeterministicEmbedder(dimension=64)
    vec, _stats = FaissVectorIndex.build(chunks, embedder)
    graph = build_revision_graph(store, rev.id)
    retriever = HybridRetriever(
        revision_id=rev.id,
        chunks=chunks,
        lexical_index=lex,
        vector_index=vec,
        embedder=embedder,
        graph=graph,
    )
    toolbox = InvestigatorToolbox(
        store,
        rev.id,
        retriever=retriever,
        graph=graph,
        snapshot_root=root,
    )
    return store, rev.id, toolbox


def test_successful_investigation_executes_tools_wraps_data_and_persists_trace() -> None:
    store, rev_id, toolbox = _build_toolbox_for_dir(PY_BASIC_ROOT)
    login_sym = next(
        s for s in store.list_symbols(rev_id) if s.qualified_name == "pkg.service.AuthService.login"
    )

    final_json = json.dumps(
        {
            "answer_summary": "AuthService.login normalizes the username and issues a token.",
            "claims": [
                {
                    "id": "c1",
                    "text": "AuthService.login formats issuer and normalized username.",
                    "kind": "fact",
                    "citations": [
                        {
                            "revision": PINNED_SHA,
                            "path": "pkg/service.py",
                            "start_line": 12,
                            "end_line": 19,
                            "symbol": "pkg.service.AuthService.login",
                        }
                    ],
                    "identifiers": ["AuthService.login", "normalize"],
                    "edge_claims": [],
                }
            ],
            "searched": [],
        }
    )

    mock = MockLLMProvider(
        [
            LLMResponse(
                content=None,
                tool_calls=(
                    ToolCallRequest(
                        id="t1", name="search_symbol", arguments={"query": "AuthService.login"}
                    ),
                ),
            ),
            LLMResponse(
                content=None,
                tool_calls=(
                    ToolCallRequest(
                        id="t2",
                        name="read_span",
                        arguments={"path": "pkg/service.py", "start": 12, "end": 19},
                    ),
                    ToolCallRequest(
                        id="t3", name="get_callees", arguments={"symbol_id": login_sym.id}
                    ),
                    ToolCallRequest(
                        id="t4",
                        name="expand_graph",
                        arguments={"symbol_id": login_sym.id, "depth": 1},
                    ),
                ),
            ),
            LLMResponse(content=final_json),
        ]
    )

    agent = InvestigatorAgent(mock, toolbox, store)
    result = agent.investigate("How does AuthService.login work?")

    assert result.status == "completed"
    assert result.tool_calls_used == 4
    assert result.answer.claims[0].kind is ClaimKind.FACT
    assert result.answer.claims[0].citations[0].path == "pkg/service.py"

    # Every tool message passed back to the LLM is wrapped as untrusted data
    tool_msgs = [m for m in mock.calls[-1].messages if m.role == "tool"]
    assert len(tool_msgs) == 4
    assert all("<untrusted_repo_data " in m.content for m in tool_msgs)

    # All 4 tool calls persisted to SQLite tool_calls in order
    stored = store.list_tool_calls(result.investigation_id)
    assert [row["step_index"] for row in stored] == [1, 2, 3, 4]
    assert [row["tool_name"] for row in stored] == [
        "search_symbol",
        "read_span",
        "get_callees",
        "expand_graph",
    ]


def test_budget_exhaustion_stops_at_8_tool_calls_and_token_cap() -> None:
    store, _rev_id, toolbox = _build_toolbox_for_dir(PY_BASIC_ROOT)

    # Mock endlessly requests search_symbol -> must stop at exactly 8 tool calls
    looping_mock = MockLLMProvider(
        handler=lambda _msgs, tools, _jm: (
            LLMResponse(
                content=None,
                tool_calls=(
                    ToolCallRequest(id="loop", name="search_symbol", arguments={"query": "login"}),
                ),
            )
            if tools
            else LLMResponse(content="not valid json so deterministic fallback fires")
        )
    )
    agent = InvestigatorAgent(looping_mock, toolbox, store, config=InvestigatorConfig())
    res = agent.investigate("Trace everything")

    assert res.status == "budget_exhausted"
    assert res.tool_calls_used == 8
    assert res.missing_note is not None
    assert "maximum tool calls (8)" in res.missing_note
    assert res.answer.claims[0].kind is ClaimKind.NOT_FOUND
    assert len(store.list_tool_calls(res.investigation_id)) == 8

    # Tight token budget stops before 8 tool calls
    tight_agent = InvestigatorAgent(
        looping_mock,
        toolbox,
        store,
        config=InvestigatorConfig(max_tool_calls=8, token_budget=400),
    )
    tight_res = tight_agent.investigate("Trace everything under tight token budget")
    assert tight_res.status == "budget_exhausted"
    assert tight_res.tool_calls_used < 8
    assert tight_res.missing_note is not None
    assert "token budget" in tight_res.missing_note


def test_abstention_returns_not_found_with_searched_terms() -> None:
    store, _rev_id, toolbox = _build_toolbox_for_dir(PY_BASIC_ROOT)

    abstain_json = json.dumps(
        {
            "answer_summary": "No GraphQL implementation exists in this repository.",
            "claims": [
                {
                    "id": "nf1",
                    "text": "GraphQL schema execution was not found in indexed files.",
                    "kind": "not_found",
                    "citations": [],
                    "identifiers": [],
                    "edge_claims": [],
                }
            ],
            "searched": [],
        }
    )
    mock = MockLLMProvider(
        [
            LLMResponse(
                content=None,
                tool_calls=(
                    ToolCallRequest(
                        id="s1", name="search_symbol", arguments={"query": "GraphQLSchema"}
                    ),
                ),
            ),
            LLMResponse(content=abstain_json),
        ]
    )

    agent = InvestigatorAgent(mock, toolbox, store)
    res = agent.investigate("Where is the GraphQL schema executor?")

    assert res.status == "abstained"
    assert res.tool_calls_used == 1
    assert res.answer.claims[0].kind is ClaimKind.NOT_FOUND
    assert "search_symbol:GraphQLSchema" in res.answer.searched


def test_tool_guardrails_reject_oversize_traversal_unindexed_and_redact_secrets(
    tmp_path: Path,
) -> None:
    fake_token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    (tmp_path / "app.py").write_text(
        f'SECRET = "{fake_token}"\ndef ping() -> str:\n    return "ok"\n',
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("DB_PASS=supersecret\n", encoding="utf-8")

    store, rev_id, toolbox = _build_toolbox_for_dir(tmp_path)
    ping_sym = next(s for s in store.list_symbols(rev_id) if s.name == "ping")

    # Secret inside indexed file is redacted in read_span output
    ok_span = toolbox.execute("read_span", {"path": "app.py", "start": 1, "end": 3})
    assert ok_span.ok is True
    assert fake_token not in ok_span.wrapped_output
    assert "[REDACTED" in ok_span.wrapped_output
    assert ok_span.wrapped_output.startswith('<untrusted_repo_data source="tool:read_span">')

    # Guardrail rejections
    assert toolbox.execute("read_span", {"path": "app.py", "start": 1, "end": 121}).ok is False
    assert toolbox.execute("read_span", {"path": "../outside.py", "start": 1, "end": 2}).ok is False
    assert toolbox.execute("read_span", {"path": ".env", "start": 1, "end": 1}).ok is False
    assert toolbox.execute("expand_graph", {"symbol_id": ping_sym.id, "depth": 3}).ok is False
    assert toolbox.execute("unknown_tool", {}).ok is False

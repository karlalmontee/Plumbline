"""Tests for POST /api/revisions/{id}/ask: verification, caching, and rate limiting (step 32)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from plumbline.api import create_app
from plumbline.api.rate_limit import InMemoryRateLimiter
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn, RevisionStatus
from plumbline.db.store import Store
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.llm import LLMResponse, MockLLMProvider, ToolCallRequest
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot

PY_BASIC_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_basic"
PINNED_SHA = "c" * 40


def _seed_store() -> tuple[Store, int]:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)

    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/ask", display_name="owner/ask")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha=PINNED_SHA,
            parser_version="0.6.0",
            config_hash="cfg-ask",
        )
    )
    report = scan_snapshot(PY_BASIC_ROOT, ScanLimits())
    store.save_files_atomic(
        rev.id,
        [
            FileIn(
                revision_id=rev.id,
                path=af.path,
                language=af.language,
                size_bytes=af.size_bytes,
                content_hash=af.content_hash,
            )
            for af in report.allowed
        ],
    )
    registry = ParserRegistry([PythonTreeSitterParser()])
    results, coverage = parse_snapshot(PY_BASIC_ROOT, report.allowed, registry)
    edges = collect_revision_edges(results)
    store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in results})
    store.set_revision_parser_coverage(rev.id, coverage)
    persist_parsed_revision(store, rev.id, PY_BASIC_ROOT, report.allowed, results, edges)
    store.set_revision_status(rev.id, RevisionStatus.READY)
    return store, rev.id


def test_ask_endpoint_runs_agent_verifier_and_serves_repeat_from_cache() -> None:
    store, rev_id = _seed_store()

    final_answer = json.dumps(
        {
            "answer_summary": "AuthService.login calls normalize to format usernames.",
            "claims": [
                {
                    "id": "c1",
                    "text": "AuthService.login invokes normalize on the username.",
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
                    "edge_claims": [
                        {
                            "source": "pkg.service.AuthService.login",
                            "target": "pkg.service.AuthService.login.normalize",
                            "edge_type": "CALLS",
                        }
                    ],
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
                        id="s1", name="search_symbol", arguments={"query": "AuthService.login"}
                    ),
                ),
            ),
            LLMResponse(content=final_answer),
        ]
    )

    app = create_app(
        store=store,
        llm_provider=mock,
        ask_rate_limiter=InMemoryRateLimiter(max_requests=10, window_seconds=60.0),
        snapshot_root_resolver=lambda _rid: PY_BASIC_ROOT,
    )
    client = TestClient(app)

    # First call: runs agent + verifier, not cached
    r1 = client.post(f"/api/revisions/{rev_id}/ask", json={"question": "How does login work?"})
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["cached"] is False
    assert body1["status"] == "completed"
    assert body1["tool_calls_used"] == 1
    assert body1["trace"][0]["tool_name"] == "search_symbol"
    assert body1["claims"][0]["status"] == "verified"
    assert len(body1["claims"][0]["edge_evidence"]) == 1
    assert len(mock.calls) == 2

    # Second call with differently cased/spaced question: served from cache, ZERO new LLM calls
    r2 = client.post(
        f"/api/revisions/{rev_id}/ask",
        json={"question": "  HOW   DOES login WORK?  "},
    )
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["cached"] is True
    assert body2["claims"] == body1["claims"]
    assert body2["trace"] == body1["trace"]
    assert len(mock.calls) == 2


def test_ask_endpoint_rate_limiting_and_structured_errors() -> None:
    store, rev_id = _seed_store()
    bad_mock = MockLLMProvider(["not json at all"])

    app = create_app(
        store=store,
        llm_provider=bad_mock,
        ask_rate_limiter=InMemoryRateLimiter(max_requests=2, window_seconds=60.0),
        snapshot_root_resolver=lambda _rid: PY_BASIC_ROOT,
    )
    client = TestClient(app)

    # 1. Invalid model output rejected with structured 502 error (never silently repaired)
    r_bad = client.post(f"/api/revisions/{rev_id}/ask", json={"question": "q1"})
    assert r_bad.status_code == 502
    assert r_bad.json()["error"]["code"] == "internal_error"

    # 2. Unknown revision returns structured 404
    r_404 = client.post("/api/revisions/99999/ask", json={"question": "q2"})
    assert r_404.status_code == 404
    assert r_404.json()["error"]["code"] == "not_found"

    # 3. Third request from same IP hits per-IP rate limit -> structured 429
    r_429 = client.post(f"/api/revisions/{rev_id}/ask", json={"question": "q3"})
    assert r_429.status_code == 429
    err = r_429.json()["error"]
    assert err["code"] == "rate_limited"
    assert "request_id" in err


def test_file_span_endpoint_returns_highlighted_lines_and_rejects_traversal() -> None:
    store, rev_id = _seed_store()
    app = create_app(
        store=store,
        snapshot_root_resolver=lambda _rid: PY_BASIC_ROOT,
    )
    client = TestClient(app)

    res = client.get(
        f"/api/revisions/{rev_id}/files/span",
        params={"path": "pkg/service.py", "start_line": 12, "end_line": 15, "context_lines": 2},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["revision_id"] == rev_id
    assert body["commit_sha"] == PINNED_SHA
    assert body["path"] == "pkg/service.py"
    assert body["source"] == "snapshot"
    assert body["highlight_start"] == 12
    assert body["highlight_end"] == 15
    assert body["start_line"] == 10
    assert body["end_line"] == 17
    highlighted = [ln["line_number"] for ln in body["lines"] if ln["highlighted"]]
    assert highlighted == [12, 13, 14, 15]

    # Traversal rejected with 400
    bad = client.get(
        f"/api/revisions/{rev_id}/files/span",
        params={"path": "../secrets.env", "start_line": 1, "end_line": 2},
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "bad_request"

    # Missing file returns 404
    missing = client.get(
        f"/api/revisions/{rev_id}/files/span",
        params={"path": "pkg/does_not_exist.py", "start_line": 1, "end_line": 2},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_file_span_endpoint_falls_back_to_stored_chunks_when_snapshot_absent() -> None:
    store, rev_id = _seed_store()
    app = create_app(store=store, snapshot_root_resolver=None)
    client = TestClient(app)

    res = client.get(
        f"/api/revisions/{rev_id}/files/span",
        params={"path": "pkg/service.py", "start_line": 12, "end_line": 14, "context_lines": 1},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "chunks"
    assert any(ln["highlighted"] and ln["line_number"] == 12 for ln in body["lines"])

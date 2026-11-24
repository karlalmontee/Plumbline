"""Tests for contextual/naive chunking, identifier-aware tokenization, and FTS5 BM25 (step 22)."""

from __future__ import annotations

from pathlib import Path

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import SymbolKind
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot
from plumbline.search import (
    ChunkSpec,
    LexicalIndex,
    build_contextual_chunks,
    build_fts_query,
    build_naive_chunks,
    tokenize_for_fts,
    tokenize_identifier,
    tokenize_text,
)

PY_BASIC_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_basic"


# ===================================================================== identifier tokenizer


def test_tokenize_identifier_splits_camel_and_snake_keeping_original() -> None:
    assert tokenize_identifier("getUserById") == ["getuserbyid", "get", "user", "by", "id"]
    assert tokenize_identifier("parse_http_header") == [
        "parse_http_header",
        "parse",
        "http",
        "header",
    ]
    assert tokenize_identifier("HTTPResponseParser") == [
        "httpresponseparser",
        "http",
        "response",
        "parser",
    ]
    assert tokenize_identifier("oauth2Token") == [
        "oauth2token",
        "oauth2",
        "oauth",
        "2",
        "token",
    ]
    assert tokenize_identifier("   ") == []


def test_tokenize_text_and_fts_query_safety() -> None:
    tokens = tokenize_text("AuthService.verify_token(userId)")
    assert "authservice" in tokens
    assert "auth" in tokens
    assert "service" in tokens
    assert "verify_token" in tokens
    assert "verify" in tokens
    assert "token" in tokens
    assert "userid" in tokens

    # FTS5 reserved operators and punctuation never break MATCH syntax
    fts_q = build_fts_query('NOT OR AND "foo-bar" AuthService.login()')
    assert '"not"' in fts_q
    assert '"authservice"' in fts_q
    assert '"login"' in fts_q
    assert build_fts_query("   ... () ---") == ""
    assert "parse_http_header" in tokenize_for_fts("parse_http_header")


# ===================================================================== chunking & redaction


def test_contextual_chunks_prefix_metadata_spans_and_redact_secrets_before_chunking() -> None:
    fake_token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    source = (
        '"""Auth helper module."""\n'
        "\n"
        f'API_KEY = "{fake_token}"\n'
        "\n"
        "def verify_credentials(username: str, secret: str) -> bool:\n"
        '    """Check credentials against stored digest."""\n'
        f'    fallback = "{fake_token}"\n'
        "    return bool(username and secret and fallback)\n"
    )
    parser = PythonTreeSitterParser()
    parsed = parser.parse("auth/checker.py", source.encode("utf-8"))
    chunks = build_contextual_chunks("auth/checker.py", source, parsed.symbols)

    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.qualified_name == "auth.checker.verify_credentials"
    assert chunk.start_line == 5
    assert chunk.end_line == 8
    assert "path: auth/checker.py" in chunk.header
    assert "symbol: auth.checker.verify_credentials (function)" in chunk.header
    assert "signature: def verify_credentials(username: str, secret: str) -> bool:" in chunk.header
    assert "docstring: Check credentials against stored digest." in chunk.header
    assert fake_token not in chunk.text
    assert fake_token not in chunk.header
    assert fake_token not in chunk.contextual_text
    assert "[REDACTED" in chunk.text


def test_contextual_chunker_falls_back_to_line_aware_windows_for_unparsed_files() -> None:
    lines = [f"line {i}: config value" for i in range(1, 91)]
    source = "\n".join(lines) + "\n"

    chunks = build_contextual_chunks("config/settings.ini", source, symbols=())
    assert [(c.start_line, c.end_line) for c in chunks] == [
        (1, 40),
        (36, 75),
        (71, 90),
    ]
    assert all(c.qualified_name is None for c in chunks)
    assert chunks[0].header == "path: config/settings.ini\nlines: 1-40"


def test_naive_baseline_chunker_uses_fixed_40_line_windows_and_redacts() -> None:
    fake_aws = "AKIA" + "IOSFODNN7EXAMPLE"
    lines = [f"x_{i} = {i}" for i in range(1, 96)]
    lines[44] = f'KEY = "{fake_aws}"'
    source = "\n".join(lines) + "\n"

    chunks = build_naive_chunks("pkg/big.py", source)
    assert [(c.start_line, c.end_line) for c in chunks] == [
        (1, 40),
        (41, 80),
        (81, 95),
    ]
    assert fake_aws not in chunks[1].text
    assert "[REDACTED" in chunks[1].text


# ===================================================================== FTS5 BM25 search


def test_exact_identifier_search_returns_defining_symbol_first_on_fixture_repo() -> None:
    conn = connect(":memory:")
    apply_migrations(conn)

    report = scan_snapshot(PY_BASIC_ROOT, ScanLimits())
    registry = ParserRegistry([PythonTreeSitterParser()])
    results, _coverage = parse_snapshot(PY_BASIC_ROOT, report.allowed, registry)

    all_chunks: list[ChunkSpec] = []
    parsed_by_path = {r.path: r for r in results}
    for af in report.allowed:
        raw_text = (PY_BASIC_ROOT / af.path).read_bytes().decode("utf-8", errors="replace")
        parsed = parsed_by_path.get(af.path)
        syms = parsed.symbols if parsed is not None else ()
        all_chunks.extend(build_contextual_chunks(af.path, raw_text, syms))

    index = LexicalIndex(conn)
    indexed_count = index.index_chunks(revision_id=1, chunks=all_chunks)
    assert indexed_count == len(all_chunks)

    # Every uniquely named function/method/class in py_basic ranks #1 when searched by exact name
    non_module_syms = [
        sym for res in results for sym in res.symbols if sym.kind is not SymbolKind.MODULE
    ]
    name_counts: dict[str, int] = {}
    for sym in non_module_syms:
        name_counts[sym.name] = name_counts.get(sym.name, 0) + 1

    unique_syms = [sym for sym in non_module_syms if name_counts[sym.name] == 1]
    assert len(unique_syms) >= 3

    for sym in unique_syms:
        hits = index.search(revision_id=1, query=sym.name, limit=5)
        assert hits, f"Expected lexical hit for {sym.name}"
        assert hits[0].qualified_name == sym.qualified_name
        assert hits[0].score > 0.0

    # Qualified-name search also returns the defining symbol first
    for sym in non_module_syms[:5]:
        hits = index.search(revision_id=1, query=sym.qualified_name, limit=5)
        assert hits
        assert hits[0].qualified_name == sym.qualified_name

    # Revision isolation: searching an unindexed revision returns no hits
    assert index.search(revision_id=999, query=unique_syms[0].name, limit=5) == []

"""Tests for Tree-sitter TypeScript/JavaScript symbols, exports, and import resolution (step 43)."""

from __future__ import annotations

from pathlib import Path

from plumbline.db.models import EdgeType, ParseStatus, ResolutionMethod, SymbolKind
from plumbline.ingest.persist import collect_revision_edges
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import (
    JavaScriptTreeSitterParser,
    ParserRegistry,
    TypeScriptImportResolver,
    TypeScriptTreeSitterParser,
    load_tsconfig_paths,
    parse_snapshot,
)

TS_BASIC_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "ts_basic"


def test_ts_and_js_parser_extracts_functions_classes_methods_and_exports() -> None:
    report = scan_snapshot(TS_BASIC_ROOT, ScanLimits())
    registry = ParserRegistry([TypeScriptTreeSitterParser(), JavaScriptTreeSitterParser()])
    results, coverage = parse_snapshot(TS_BASIC_ROOT, report.allowed, registry)

    by_path = {r.path: r for r in results}
    assert "src/auth/service.ts" in by_path
    assert "src/auth/helpers.js" in by_path
    assert "src/app.tsx" in by_path
    assert coverage.ok.files >= 6

    service = by_path["src/auth/service.ts"]
    assert service.parse_status is ParseStatus.OK
    sym_map = {s.qualified_name: s for s in service.symbols}
    assert "src.auth.service.AuthService" in sym_map
    assert sym_map["src.auth.service.AuthService"].kind is SymbolKind.CLASS
    assert "BaseEntity" in sym_map["src.auth.service.AuthService"].bases
    assert "src.auth.service.AuthService.login" in sym_map
    assert sym_map["src.auth.service.AuthService.login"].kind is SymbolKind.METHOD
    assert sym_map["src.auth.service.AuthService.login"].is_async is True

    helpers = by_path["src/auth/helpers.js"]
    assert helpers.language == "javascript"
    helper_names = {s.name for s in helpers.symbols if s.kind is SymbolKind.FUNCTION}
    assert {"isValidToken", "hashToken"} <= helper_names

    shared_idx = by_path["src/shared/index.ts"]
    export_names = {(e.name, e.local_name, e.source, e.is_wildcard) for e in shared_idx.exports}
    assert ("normalizeName", "normalizeName", "./format", False) in export_names
    assert ("cleanName", "normalizeName", "./format", False) in export_names
    assert ("*", None, "./types", True) in export_names


def test_ts_import_resolver_handles_tsconfig_paths_relative_and_reexports() -> None:
    tsconfig = load_tsconfig_paths(TS_BASIC_ROOT)
    assert tsconfig.base_url == ""
    assert any(pat == "@/*" for pat, _ in tsconfig.paths)

    report = scan_snapshot(TS_BASIC_ROOT, ScanLimits())
    registry = ParserRegistry([TypeScriptTreeSitterParser(), JavaScriptTreeSitterParser()])
    results, _cov = parse_snapshot(TS_BASIC_ROOT, report.allowed, registry)

    resolver = TypeScriptImportResolver(results, snapshot_root=TS_BASIC_ROOT)
    resolved_all = resolver.resolve_all()

    # src/auth/service.ts: @shared barrel re-export + @shared/format default + ./helpers relative
    svc_imports = resolved_all["src/auth/service.ts"]
    by_local = {r.raw.local_name: r for r in svc_imports}

    assert by_local["normalizeName"].is_external is False
    assert by_local["normalizeName"].target_path == "src/shared/format.ts"
    assert by_local["normalizeName"].target_symbol == "src.shared.format.normalizeName"
    assert by_local["normalizeName"].is_reexport is True

    assert by_local["BaseEntity"].is_external is False
    assert by_local["BaseEntity"].target_path == "src/shared/types.ts"
    assert by_local["BaseEntity"].target_symbol == "src.shared.types.BaseEntity"
    assert by_local["BaseEntity"].is_reexport is True

    assert by_local["formatLabel"].is_external is False
    assert by_local["formatLabel"].target_path == "src/shared/format.ts"
    assert by_local["formatLabel"].target_symbol == "src.shared.format.formatLabel"

    assert by_local["isValidToken"].is_external is False
    assert by_local["isValidToken"].target_path == "src/auth/helpers.js"
    assert by_local["isValidToken"].target_symbol == "src.auth.helpers.isValidToken"

    # src/app.tsx: react is external; @/auth/service & @shared cleanName alias resolve
    app_imports = {r.raw.local_name: r for r in resolved_all["src/app.tsx"]}
    assert app_imports["React"].is_external is True
    assert app_imports["AuthService"].target_path == "src/auth/service.ts"
    assert app_imports["AuthService"].target_symbol == "src.auth.service.AuthService"
    assert app_imports["cleanName"].target_path == "src/shared/format.ts"
    assert app_imports["cleanName"].target_symbol == "src.shared.format.normalizeName"
    assert app_imports["cleanName"].is_reexport is True


def test_collect_revision_edges_emits_ts_defines_and_imports_edges() -> None:
    report = scan_snapshot(TS_BASIC_ROOT, ScanLimits())
    registry = ParserRegistry([TypeScriptTreeSitterParser(), JavaScriptTreeSitterParser()])
    results, _cov = parse_snapshot(TS_BASIC_ROOT, report.allowed, registry)

    edges = collect_revision_edges(results, snapshot_root=TS_BASIC_ROOT)
    defines = {(e.source_symbol, e.target_symbol) for e in edges if e.edge_type is EdgeType.DEFINES}
    imports = {
        (e.source_symbol, e.target_symbol, e.resolution_method)
        for e in edges
        if e.edge_type is EdgeType.IMPORTS
    }

    assert ("src.auth.service.AuthService", "src.auth.service.AuthService.login") in defines
    assert (
        "src.app",
        "src.shared.format.normalizeName",
        ResolutionMethod.REEXPORT,
    ) in imports
    assert (
        "src.app",
        "src.auth.service.AuthService",
        ResolutionMethod.IMPORT_MAP,
    ) in imports


def test_ts_parser_tolerates_syntax_errors_with_partial_status() -> None:
    parser = TypeScriptTreeSitterParser()
    broken = b"export function ok(): number { return 1; }\nexport function broken( { {\n"
    res = parser.parse("src/broken.ts", broken)
    assert res.has_errors is True
    assert res.parse_status is ParseStatus.PARTIAL
    assert any(s.name == "ok" for s in res.symbols)

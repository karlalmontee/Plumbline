"""Persist symbols, edges, and contextual chunks with strict consistency checks (step 15)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

from plumbline.db.models import (
    ChunkIn,
    EdgeIn,
    EdgeOrigin,
    EdgeType,
    ParseStatus,
    ResolutionMethod,
    SymbolIn,
    SymbolKind,
)
from plumbline.db.store import Store
from plumbline.ingest.scanner import ScannedFile
from plumbline.parser.base import ParsedSymbol, ParseResult
from plumbline.parser.imports import ModuleResolver
from plumbline.parser.ts_imports import TypeScriptImportResolver
from plumbline.resolver.calls import (
    CONFIDENCE_IMPORT_MAP,
    CONFIDENCE_MODULE_ATTR,
    CONFIDENCE_REEXPORT,
    CallResolver,
    ResolvedEdge,
)
from plumbline.security.secrets import redact

_FALLBACK_WINDOW_LINES = 40


class ConsistencyError(ValueError):
    """Raised when a symbol span or edge endpoint violates repository consistency."""


def collect_revision_edges(
    results: Sequence[ParseResult],
    *,
    snapshot_root: Path | None = None,
) -> list[ResolvedEdge]:
    """Collect DEFINES, IMPORTS, EXTENDS, CALLS, and REFERENCES edges across ``results``."""
    known_symbols = {sym.qualified_name for res in results for sym in res.symbols}
    edges: list[ResolvedEdge] = []

    # 1. DEFINES edges from parser containment hierarchy.
    for res in results:
        local_qnames = {sym.qualified_name for sym in res.symbols}
        for sym in res.symbols:
            if sym.parent_qualified_name is not None and sym.parent_qualified_name in local_qnames:
                edges.append(
                    ResolvedEdge(
                        source_symbol=sym.parent_qualified_name,
                        target_symbol=sym.qualified_name,
                        edge_type=EdgeType.DEFINES,
                        origin=EdgeOrigin.PARSER,
                        resolution_method=None,
                        confidence=1.0,
                        evidence_path=res.path,
                        evidence_start=sym.start_line,
                        evidence_end=sym.end_line,
                    )
                )

    # 2. IMPORTS edges from resolved internal imports (Python + TypeScript/JavaScript).
    py_results = [r for r in results if r.language == "python"]
    ts_results = [r for r in results if r.language in ("typescript", "javascript")]
    mod_resolver = ModuleResolver(py_results) if py_results else None
    ts_resolver = (
        TypeScriptImportResolver(ts_results, snapshot_root=snapshot_root) if ts_results else None
    )

    for res in results:
        if res.module_name not in known_symbols:
            continue
        if res.language == "python" and mod_resolver is not None:
            resolved_imports = mod_resolver.resolve_file(res)
        elif res.language in ("typescript", "javascript") and ts_resolver is not None:
            resolved_imports = ts_resolver.resolve_file(res)
        else:
            resolved_imports = ()

        for resolved in resolved_imports:
            if resolved.is_external:
                continue
            target_qname = resolved.target_symbol or resolved.target_module
            if target_qname is None or target_qname not in known_symbols:
                continue
            if resolved.is_reexport:
                method = ResolutionMethod.REEXPORT
                conf = CONFIDENCE_REEXPORT
            elif resolved.raw.kind == "import":
                method = ResolutionMethod.MODULE_ATTR
                conf = CONFIDENCE_MODULE_ATTR
            else:
                method = ResolutionMethod.IMPORT_MAP
                conf = CONFIDENCE_IMPORT_MAP
            edges.append(
                ResolvedEdge(
                    source_symbol=res.module_name,
                    target_symbol=target_qname,
                    edge_type=EdgeType.IMPORTS,
                    origin=EdgeOrigin.RESOLVER,
                    resolution_method=method,
                    confidence=conf,
                    evidence_path=res.path,
                    evidence_start=resolved.raw.start_line,
                    evidence_end=resolved.raw.end_line,
                )
            )

    # 3. EXTENDS, CALLS, and REFERENCES edges from the call resolver.
    call_resolver = CallResolver(results, snapshot_root=snapshot_root)
    extends_edges = call_resolver.resolve_extends()
    call_edges = call_resolver.resolve_all()
    edges.extend(extends_edges)
    edges.extend(call_edges)

    # 4. ROUTES_TO edges from FastAPI/Flask route decorators:
    #    module -> handler (origin=parser) and handler -> resolved service calls (origin=resolver).
    resolved_calls_by_caller: dict[str, list[ResolvedEdge]] = {}
    for ce in call_edges:
        if ce.edge_type is EdgeType.CALLS and ce.origin is EdgeOrigin.RESOLVER:
            resolved_calls_by_caller.setdefault(ce.source_symbol, []).append(ce)

    for res in results:
        if not res.routes or res.module_name not in known_symbols:
            continue
        seen_route_targets: set[tuple[str, str]] = set()
        for route in res.routes:
            if route.handler_symbol not in known_symbols:
                continue
            pair = (res.module_name, route.handler_symbol)
            if pair not in seen_route_targets:
                seen_route_targets.add(pair)
                edges.append(
                    ResolvedEdge(
                        source_symbol=res.module_name,
                        target_symbol=route.handler_symbol,
                        edge_type=EdgeType.ROUTES_TO,
                        origin=EdgeOrigin.PARSER,
                        resolution_method=None,
                        confidence=1.0,
                        evidence_path=res.path,
                        evidence_start=route.start_line,
                        evidence_end=route.end_line,
                    )
                )
            for callee_edge in resolved_calls_by_caller.get(route.handler_symbol, ()):
                if callee_edge.target_symbol == route.handler_symbol:
                    continue
                svc_pair = (route.handler_symbol, callee_edge.target_symbol)
                if svc_pair in seen_route_targets:
                    continue
                seen_route_targets.add(svc_pair)
                edges.append(
                    ResolvedEdge(
                        source_symbol=route.handler_symbol,
                        target_symbol=callee_edge.target_symbol,
                        edge_type=EdgeType.ROUTES_TO,
                        origin=EdgeOrigin.RESOLVER,
                        resolution_method=callee_edge.resolution_method,
                        confidence=callee_edge.confidence,
                        evidence_path=callee_edge.evidence_path,
                        evidence_start=callee_edge.evidence_start,
                        evidence_end=callee_edge.evidence_end,
                    )
                )

    return edges


def validate_symbol_spans(snapshot_root: Path, results: Sequence[ParseResult]) -> None:
    """Verify every extracted symbol span maps to real defining source text on disk."""
    for res in results:
        if not res.symbols:
            continue
        file_path = snapshot_root / res.path
        if not file_path.is_file():
            raise ConsistencyError(f"parsed file {res.path!r} does not exist on disk")
        lines = file_path.read_bytes().decode("utf-8", errors="replace").splitlines()
        line_count = len(lines)

        for sym in res.symbols:
            if sym.start_line < 1 or sym.end_line < sym.start_line:
                raise ConsistencyError(
                    f"symbol {sym.qualified_name!r} has invalid span "
                    f"{res.path}:{sym.start_line}-{sym.end_line}"
                )
            if sym.kind is SymbolKind.MODULE:
                max_allowed = max(1, line_count)
                if sym.end_line > max_allowed:
                    raise ConsistencyError(
                        f"module symbol {sym.qualified_name!r} span "
                        f"{res.path}:{sym.start_line}-{sym.end_line} "
                        f"exceeds line count {max_allowed}"
                    )
                continue

            if line_count == 0 or sym.end_line > line_count:
                raise ConsistencyError(
                    f"symbol {sym.qualified_name!r} span "
                    f"{res.path}:{sym.start_line}-{sym.end_line} "
                    f"exceeds file line count {line_count}"
                )
            span_text = "\n".join(lines[sym.start_line - 1 : sym.end_line])
            if not span_text.strip() or sym.name not in span_text:
                raise ConsistencyError(
                    f"symbol {sym.qualified_name!r} span "
                    f"{res.path}:{sym.start_line}-{sym.end_line} does not contain {sym.name!r}"
                )


def validate_edge_endpoints(
    results: Sequence[ParseResult],
    edges: Sequence[ResolvedEdge],
) -> None:
    """Verify every edge's source, target, and evidence span exist in ``results``."""
    known_symbols = {sym.qualified_name for res in results for sym in res.symbols}
    file_max_lines = {res.path: max(1, res.line_count) for res in results if res.symbols}

    for edge in edges:
        if edge.source_symbol not in known_symbols:
            raise ConsistencyError(
                f"edge ({edge.edge_type.value}) source endpoint {edge.source_symbol!r} "
                f"does not exist in parsed symbols"
            )
        if edge.target_symbol not in known_symbols:
            raise ConsistencyError(
                f"edge ({edge.edge_type.value}) target endpoint {edge.target_symbol!r} "
                f"does not exist in parsed symbols"
            )
        max_line = file_max_lines.get(edge.evidence_path)
        if max_line is None:
            raise ConsistencyError(
                f"edge evidence file {edge.evidence_path!r} does not exist in parsed files"
            )
        if (
            edge.evidence_start < 1
            or edge.evidence_end < edge.evidence_start
            or edge.evidence_end > max_line
        ):
            raise ConsistencyError(
                f"edge evidence span {edge.evidence_path}:"
                f"{edge.evidence_start}-{edge.evidence_end} "
                f"exceeds file line count {max_line}"
            )


def _format_symbol_header(path: str, sym: ParsedSymbol) -> str:
    parts = [f"path: {path}", f"symbol: {sym.qualified_name} ({sym.kind.value})"]
    if sym.signature:
        parts.append(f"signature: {sym.signature}")
    if sym.docstring:
        first_line = sym.docstring.splitlines()[0].strip()
        if first_line:
            parts.append(f"doc: {first_line}")
    return "\n".join(parts)


def _chunk_hash(header: str, text: str) -> str:
    digest = hashlib.sha256(f"{header}\n{text}".encode()).hexdigest()
    return digest[:32]


def _build_symbol_chunks(
    file_id: int,
    path: str,
    lines: list[str],
    symbols: Sequence[ParsedSymbol],
    symbol_ids: dict[str, int],
) -> list[ChunkIn]:
    non_module = [s for s in symbols if s.kind is not SymbolKind.MODULE]
    targets = non_module if non_module else list(symbols)
    chunks: list[ChunkIn] = []

    for sym in targets:
        raw_slice = "\n".join(lines[sym.start_line - 1 : sym.end_line]) if lines else ""
        safe_text = redact(raw_slice)
        header = redact(_format_symbol_header(path, sym))
        chunks.append(
            ChunkIn(
                file_id=file_id,
                symbol_id=symbol_ids[sym.qualified_name],
                text=safe_text,
                header=header,
                start_line=sym.start_line,
                end_line=sym.end_line,
                chunk_hash=_chunk_hash(header, safe_text),
            )
        )
    return chunks


def _build_fallback_chunks(file_id: int, path: str, lines: list[str]) -> list[ChunkIn]:
    if not lines:
        header = f"path: {path}\nlines: 1-1"
        return [
            ChunkIn(
                file_id=file_id,
                symbol_id=None,
                text="",
                header=header,
                start_line=1,
                end_line=1,
                chunk_hash=_chunk_hash(header, ""),
            )
        ]

    chunks: list[ChunkIn] = []
    for idx in range(0, len(lines), _FALLBACK_WINDOW_LINES):
        start_line = idx + 1
        end_line = min(len(lines), idx + _FALLBACK_WINDOW_LINES)
        safe_text = redact("\n".join(lines[idx:end_line]))
        header = f"path: {path}\nlines: {start_line}-{end_line}"
        chunks.append(
            ChunkIn(
                file_id=file_id,
                symbol_id=None,
                text=safe_text,
                header=header,
                start_line=start_line,
                end_line=end_line,
                chunk_hash=_chunk_hash(header, safe_text),
            )
        )
    return chunks


def persist_parsed_revision(
    store: Store,
    revision_id: int,
    snapshot_root: Path,
    allowed_files: Sequence[ScannedFile],
    results: Sequence[ParseResult],
    edges: Sequence[ResolvedEdge],
) -> None:
    """Validate and persist all symbols, edges, and chunks for ``revision_id``."""
    validate_symbol_spans(snapshot_root, results)
    validate_edge_endpoints(results, edges)

    files_by_path = {f.path: f for f in store.list_files(revision_id) if f.skip_reason is None}
    results_by_path = {r.path: r for r in results}

    symbol_ids: dict[str, int] = {}
    for res in results:
        if not res.symbols:
            continue
        file_row = files_by_path.get(res.path)
        if file_row is None:
            raise ConsistencyError(f"file record missing in DB for parsed path {res.path!r}")
        for sym in res.symbols:
            saved_sym = store.add_symbol(
                SymbolIn(
                    file_id=file_row.id,
                    name=sym.name,
                    qualified_name=sym.qualified_name,
                    kind=sym.kind,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    signature=redact(sym.signature) if sym.signature is not None else None,
                    docstring=redact(sym.docstring) if sym.docstring is not None else None,
                )
            )
            symbol_ids[sym.qualified_name] = saved_sym.id

    for edge in edges:
        src_id = symbol_ids.get(edge.source_symbol)
        dst_id = symbol_ids.get(edge.target_symbol)
        ev_file = files_by_path.get(edge.evidence_path)
        if src_id is None or dst_id is None or ev_file is None:
            raise ConsistencyError(
                f"unresolved DB IDs for edge {edge.source_symbol!r} -> {edge.target_symbol!r}"
            )
        store.add_edge(
            EdgeIn(
                revision_id=revision_id,
                source_id=src_id,
                target_id=dst_id,
                edge_type=edge.edge_type,
                origin=edge.origin,
                resolution_method=edge.resolution_method,
                confidence=edge.confidence,
                evidence_file_id=ev_file.id,
                evidence_start=edge.evidence_start,
                evidence_end=edge.evidence_end,
            )
        )

    for af in allowed_files:
        file_row = files_by_path.get(af.path)
        if file_row is None:
            continue
        raw_bytes = (snapshot_root / af.path).read_bytes()
        lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
        parsed = results_by_path.get(af.path)
        if (
            parsed is not None
            and parsed.parse_status in (ParseStatus.OK, ParseStatus.PARTIAL)
            and parsed.symbols
        ):
            file_chunks = _build_symbol_chunks(
                file_row.id, af.path, lines, parsed.symbols, symbol_ids
            )
        else:
            file_chunks = _build_fallback_chunks(file_row.id, af.path, lines)
        for chunk in file_chunks:
            store.add_chunk(chunk)

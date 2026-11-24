"""Contextual symbol-aligned chunker and naive 40-line baseline chunker (step 22).

Secrets are ALWAYS redacted before chunking so no raw secret can cross a chunk boundary
or enter any lexical/vector index.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from plumbline.db.models import ChunkIn, SymbolKind
from plumbline.parser.base import ParsedSymbol
from plumbline.security.secrets import redact

DEFAULT_WINDOW_LINES = 40
DEFAULT_OVERLAP_LINES = 5


@dataclass(frozen=True, slots=True)
class ChunkSpec:
    """A redacted, line-bounded source chunk ready for persistence and indexing."""

    path: str
    start_line: int
    end_line: int
    header: str
    text: str
    chunk_hash: str
    symbol_name: str | None = None
    qualified_name: str | None = None
    symbol_kind: SymbolKind | None = None
    signature: str | None = None
    docstring: str | None = None

    @property
    def contextual_text(self) -> str:
        """Full chunk text prefixed with its contextual header."""
        return f"{self.header}\n{self.text}" if self.text else self.header


def _compute_chunk_hash(header: str, text: str) -> str:
    return hashlib.sha256(f"{header}\n{text}".encode()).hexdigest()[:32]


def _format_symbol_header(path: str, sym: ParsedSymbol) -> str:
    parts = [f"path: {path}", f"symbol: {sym.qualified_name} ({sym.kind.value})"]
    if sym.signature:
        parts.append(f"signature: {sym.signature}")
    if sym.docstring:
        doc_summary = " ".join(line.strip() for line in sym.docstring.splitlines() if line.strip())
        if doc_summary:
            parts.append(f"docstring: {doc_summary}")
    return redact("\n".join(parts))


def _build_line_windows(
    path: str,
    safe_lines: list[str],
    *,
    window_lines: int,
    overlap_lines: int,
) -> list[ChunkSpec]:
    if window_lines < 1:
        raise ValueError("window_lines must be >= 1")
    if overlap_lines < 0 or overlap_lines >= window_lines:
        raise ValueError("overlap_lines must be in [0, window_lines)")

    if not safe_lines:
        header = f"path: {path}\nlines: 1-1"
        return [
            ChunkSpec(
                path=path,
                start_line=1,
                end_line=1,
                header=header,
                text="",
                chunk_hash=_compute_chunk_hash(header, ""),
            )
        ]

    step = window_lines - overlap_lines
    chunks: list[ChunkSpec] = []
    idx = 0
    total = len(safe_lines)
    while idx < total:
        end_idx = min(total, idx + window_lines)
        start_line = idx + 1
        end_line = end_idx
        text = "\n".join(safe_lines[idx:end_idx])
        header = f"path: {path}\nlines: {start_line}-{end_line}"
        chunks.append(
            ChunkSpec(
                path=path,
                start_line=start_line,
                end_line=end_line,
                header=header,
                text=text,
                chunk_hash=_compute_chunk_hash(header, text),
            )
        )
        if end_idx >= total:
            break
        idx += step
    return chunks


def build_contextual_chunks(
    path: str,
    source: str,
    symbols: Sequence[ParsedSymbol] = (),
    *,
    window_lines: int = DEFAULT_WINDOW_LINES,
    overlap_lines: int = DEFAULT_OVERLAP_LINES,
) -> list[ChunkSpec]:
    """Create symbol-aligned contextual chunks, falling back to line-aware windows.

    Redacts secrets from ``source`` BEFORE slicing any chunks.
    """
    safe_source = redact(source)
    safe_lines = safe_source.splitlines()

    if not symbols:
        return _build_line_windows(
            path,
            safe_lines,
            window_lines=window_lines,
            overlap_lines=overlap_lines,
        )

    non_module = [s for s in symbols if s.kind is not SymbolKind.MODULE]
    targets = non_module if non_module else list(symbols)
    total_lines = max(1, len(safe_lines))

    chunks: list[ChunkSpec] = []
    for sym in targets:
        start_line = max(1, min(sym.start_line, total_lines))
        end_line = max(start_line, min(sym.end_line, total_lines))
        text = "\n".join(safe_lines[start_line - 1 : end_line]) if safe_lines else ""
        header = _format_symbol_header(path, sym)
        chunks.append(
            ChunkSpec(
                path=path,
                start_line=start_line,
                end_line=end_line,
                header=header,
                text=text,
                chunk_hash=_compute_chunk_hash(header, text),
                symbol_name=sym.name,
                qualified_name=sym.qualified_name,
                symbol_kind=sym.kind,
                signature=redact(sym.signature) if sym.signature else None,
                docstring=redact(sym.docstring) if sym.docstring else None,
            )
        )
    return chunks


def build_naive_chunks(
    path: str,
    source: str,
    *,
    window_lines: int = DEFAULT_WINDOW_LINES,
) -> list[ChunkSpec]:
    """Naive baseline chunker: fixed non-overlapping 40-line windows (Spec Section 6, Config A).

    Redacts secrets from ``source`` BEFORE slicing any chunks.
    """
    safe_source = redact(source)
    safe_lines = safe_source.splitlines()
    return _build_line_windows(path, safe_lines, window_lines=window_lines, overlap_lines=0)


def chunk_specs_to_chunk_ins(
    file_id: int,
    specs: Sequence[ChunkSpec],
    symbol_ids_by_qname: Mapping[str, int] | None = None,
) -> list[ChunkIn]:
    """Convert ``ChunkSpec`` objects into DB ``ChunkIn`` models."""
    sym_map = symbol_ids_by_qname or {}
    return [
        ChunkIn(
            file_id=file_id,
            symbol_id=sym_map.get(spec.qualified_name) if spec.qualified_name else None,
            text=spec.text,
            header=spec.header,
            start_line=spec.start_line,
            end_line=spec.end_line,
            chunk_hash=spec.chunk_hash,
        )
        for spec in specs
    ]

"""TypeScript/JavaScript import resolver with tsconfig paths and re-exports (step 43)."""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plumbline.db.models import SymbolKind
from plumbline.parser.base import ParsedImport, ParsedSymbol, ParseResult
from plumbline.parser.imports import ResolvedImport

_TS_JS_LANGUAGES: frozenset[str] = frozenset({"typescript", "javascript"})

_RESOLVE_EXTENSIONS: tuple[str, ...] = (
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
)

_INDEX_FILENAMES: tuple[str, ...] = (
    "index.ts",
    "index.tsx",
    "index.mts",
    "index.cts",
    "index.js",
    "index.jsx",
    "index.mjs",
    "index.cjs",
)

_JS_EXT_RE = re.compile(r"\.(?:[cm]?js|jsx)$")
_LINE_COMMENT_RE = re.compile(r"(?m)(?<!:)//[^\n]*")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


@dataclass(frozen=True, slots=True)
class TsConfigPaths:
    """Subset of ``tsconfig.json`` / ``jsconfig.json`` needed for static module resolution."""

    base_url: str | None = None
    paths: tuple[tuple[str, tuple[str, ...]], ...] = ()


def _parse_jsonc(raw: str) -> dict[str, Any]:
    no_block = _BLOCK_COMMENT_RE.sub("", raw)
    no_line = _LINE_COMMENT_RE.sub("", no_block)
    clean = _TRAILING_COMMA_RE.sub(r"\1", no_line)
    parsed = json.loads(clean)
    return parsed if isinstance(parsed, dict) else {}


def load_tsconfig_paths(snapshot_root: Path | None) -> TsConfigPaths:
    """Read ``compilerOptions.baseUrl`` and ``compilerOptions.paths`` from tsconfig/jsconfig."""
    if snapshot_root is None:
        return TsConfigPaths()

    for filename in ("tsconfig.json", "jsconfig.json"):
        cfg_path = snapshot_root / filename
        if not cfg_path.is_file():
            continue
        try:
            data = _parse_jsonc(cfg_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue

        compiler = data.get("compilerOptions")
        if not isinstance(compiler, dict):
            return TsConfigPaths()

        raw_base = compiler.get("baseUrl")
        base_url = raw_base.strip().strip("/") if isinstance(raw_base, str) else None
        if base_url == ".":
            base_url = ""

        raw_paths = compiler.get("paths")
        parsed_paths: list[tuple[str, tuple[str, ...]]] = []
        if isinstance(raw_paths, dict):
            for pattern, targets in raw_paths.items():
                if isinstance(pattern, str) and isinstance(targets, list):
                    valid_targets = tuple(
                        t.strip().lstrip("./") for t in targets if isinstance(t, str) and t.strip()
                    )
                    if valid_targets:
                        parsed_paths.append((pattern, valid_targets))

        return TsConfigPaths(base_url=base_url, paths=tuple(parsed_paths))

    return TsConfigPaths()


class TypeScriptImportResolver:
    """Resolves TypeScript/JavaScript relative, tsconfig-aliased, and re-exported imports."""

    def __init__(
        self,
        results: Sequence[ParseResult],
        *,
        snapshot_root: Path | None = None,
        tsconfig: TsConfigPaths | None = None,
    ) -> None:
        ts_results = [r for r in results if r.language in _TS_JS_LANGUAGES]
        self._by_path: dict[str, ParseResult] = {r.path: r for r in ts_results}
        self._tsconfig = tsconfig if tsconfig is not None else load_tsconfig_paths(snapshot_root)

        self._top_symbols: dict[str, dict[str, ParsedSymbol]] = {}
        for res in ts_results:
            top: dict[str, ParsedSymbol] = {}
            for sym in res.symbols:
                if sym.kind is SymbolKind.MODULE:
                    continue
                if sym.parent_qualified_name == res.module_name:
                    top[sym.name] = sym
            self._top_symbols[res.path] = top

    def _match_path_candidate(self, candidate: str) -> ParseResult | None:
        norm = posixpath.normpath(candidate).lstrip("./")
        if norm in self._by_path:
            return self._by_path[norm]

        # Standard TypeScript ESM convention: import "./foo.js" resolves to "foo.ts" / "foo.tsx".
        stem = _JS_EXT_RE.sub("", norm)
        for base in (norm, stem):
            for ext in _RESOLVE_EXTENSIONS:
                hit = self._by_path.get(f"{base}{ext}")
                if hit is not None:
                    return hit

        for idx_name in _INDEX_FILENAMES:
            hit = self._by_path.get(f"{norm}/{idx_name}")
            if hit is not None:
                return hit

        return None

    def resolve_specifier(self, source_path: str, specifier: str) -> ParseResult | None:
        """Resolve an import/export specifier to a target ``ParseResult`` (or None if external)."""
        if not specifier:
            return None

        # 1. Relative import (`./...` or `../...`)
        if specifier.startswith(("./", "../")) or specifier in (".", ".."):
            src_dir = posixpath.dirname(source_path)
            joined = posixpath.join(src_dir, specifier) if src_dir else specifier
            return self._match_path_candidate(joined)

        # 2. tsconfig.json `paths` aliases
        for pattern, targets in self._tsconfig.paths:
            if "*" in pattern:
                prefix, suffix = pattern.split("*", 1)
                if specifier.startswith(prefix) and specifier.endswith(suffix):
                    matched_mid = specifier[len(prefix) : len(specifier) - len(suffix) or None]
                    for target_tpl in targets:
                        replaced = target_tpl.replace("*", matched_mid)
                        if self._tsconfig.base_url:
                            replaced = posixpath.join(self._tsconfig.base_url, replaced)
                        hit = self._match_path_candidate(replaced)
                        if hit is not None:
                            return hit
            elif specifier == pattern:
                for target_path in targets:
                    candidate = (
                        posixpath.join(self._tsconfig.base_url, target_path)
                        if self._tsconfig.base_url
                        else target_path
                    )
                    hit = self._match_path_candidate(candidate)
                    if hit is not None:
                        return hit

        # 3. tsconfig.json `baseUrl` fallback
        if self._tsconfig.base_url is not None:
            candidate = (
                posixpath.join(self._tsconfig.base_url, specifier)
                if self._tsconfig.base_url
                else specifier
            )
            hit = self._match_path_candidate(candidate)
            if hit is not None:
                return hit

        return None

    def get_exports(
        self, file_path: str, _visited: set[str] | None = None
    ) -> dict[str, tuple[str, str | None, bool]]:
        """Return exported bindings of ``file_path``.

        Maps ``exported_name -> (target_path, target_qualified_symbol, is_reexport)``.
        """
        res = self._by_path.get(file_path)
        if res is None:
            return {}
        visited = set() if _visited is None else _visited
        if file_path in visited:
            return {}
        visited.add(file_path)

        out: dict[str, tuple[str, str | None, bool]] = {}
        local_syms = self._top_symbols.get(file_path, {})

        for exp in res.exports:
            if exp.source is not None:
                target_file = self.resolve_specifier(file_path, exp.source)
                if target_file is None:
                    continue
                sub_exports = self.get_exports(target_file.path, visited)
                if exp.is_wildcard:
                    for name, (tpath, tsym, _re) in sub_exports.items():
                        if name != "default":
                            out.setdefault(name, (tpath, tsym, True))
                elif exp.local_name and exp.local_name in sub_exports:
                    tpath, tsym, _re = sub_exports[exp.local_name]
                    out[exp.name] = (tpath, tsym, True)
                elif exp.local_name:
                    sym = self._top_symbols.get(target_file.path, {}).get(exp.local_name)
                    out[exp.name] = (
                        target_file.path,
                        sym.qualified_name if sym is not None else None,
                        True,
                    )
            else:
                sym = local_syms.get(exp.local_name or exp.name)
                if sym is not None:
                    out[exp.name] = (file_path, sym.qualified_name, False)

        # Fallback: expose top-level symbols if the file uses implicit/CommonJS style
        for name, sym in local_syms.items():
            out.setdefault(name, (file_path, sym.qualified_name, False))

        return out

    def resolve_file(self, source: ParseResult) -> tuple[ResolvedImport, ...]:
        """Resolve every TS/JS import in ``source``."""
        if source.language not in _TS_JS_LANGUAGES:
            return ()
        return tuple(self._resolve_one(source, imp) for imp in source.imports)

    def resolve_all(self) -> dict[str, tuple[ResolvedImport, ...]]:
        """Resolve imports for all TS/JS parsed files keyed by relative file path."""
        return {path: self.resolve_file(res) for path, res in self._by_path.items()}

    def _resolve_one(self, source: ParseResult, imp: ParsedImport) -> ResolvedImport:
        specifier = imp.module or ""
        target = self.resolve_specifier(source.path, specifier)
        if target is None:
            return ResolvedImport(
                source_path=source.path,
                source_module=source.module_name,
                raw=imp,
                is_external=True,
                resolution_method="external",
            )

        if imp.kind == "import" or imp.name in (None, "*"):
            return ResolvedImport(
                source_path=source.path,
                source_module=source.module_name,
                raw=imp,
                is_external=False,
                target_path=target.path,
                target_module=target.module_name,
                target_symbol=None,
                is_reexport=False,
                resolution_method="module_attr",
            )

        exports = self.get_exports(target.path)
        if imp.name in exports:
            tpath, tsym, is_reexport = exports[imp.name]
            tmod = (
                self._by_path[tpath].module_name if tpath in self._by_path else target.module_name
            )
            return ResolvedImport(
                source_path=source.path,
                source_module=source.module_name,
                raw=imp,
                is_external=False,
                target_path=tpath,
                target_module=tmod,
                target_symbol=tsym,
                is_reexport=is_reexport,
                resolution_method="reexport" if is_reexport else "import_map",
            )

        return ResolvedImport(
            source_path=source.path,
            source_module=source.module_name,
            raw=imp,
            is_external=False,
            target_path=target.path,
            target_module=target.module_name,
            target_symbol=None,
            is_reexport=False,
            resolution_method="import_map",
        )

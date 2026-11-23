"""Python import and module resolver with __init__.py re-export and __all__ support (step 11)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from plumbline.db.models import SymbolKind
from plumbline.parser.base import ParsedImport, ParsedSymbol, ParseResult


@dataclass(frozen=True, slots=True)
class ResolvedImport:
    """Resolution outcome for a single ``ParsedImport`` statement."""

    source_path: str
    source_module: str
    raw: ParsedImport
    is_external: bool
    target_path: str | None = None
    target_module: str | None = None
    target_symbol: str | None = None
    is_reexport: bool = False
    resolution_method: str = "external"


def _is_package_file(rel_path: str) -> bool:
    name = rel_path.rsplit("/", 1)[-1]
    return name in ("__init__.py", "__init__.pyi")


def _resolve_relative_module(source: ParseResult, level: int, module: str | None) -> str | None:
    if level <= 0:
        return module
    parts = source.module_name.split(".")
    pkg_parts = parts if _is_package_file(source.path) else parts[:-1]
    up = level - 1
    if up > len(pkg_parts):
        return None
    base = pkg_parts[: len(pkg_parts) - up] if up > 0 else list(pkg_parts)
    if module:
        base.extend(module.split("."))
    return ".".join(base) if base else None


class ModuleResolver:
    """Resolves Python imports across parsed files in a repository."""

    def __init__(self, results: Sequence[ParseResult]) -> None:
        self._by_module: dict[str, ParseResult] = {r.module_name: r for r in results}
        self._top_symbols: dict[str, dict[str, ParsedSymbol]] = {}
        for res in results:
            mod_prefix = f"{res.module_name}."
            top: dict[str, ParsedSymbol] = {}
            for sym in res.symbols:
                if sym.kind is SymbolKind.MODULE:
                    continue
                if sym.parent_qualified_name == res.module_name or (
                    sym.qualified_name == f"{mod_prefix}{sym.name}"
                ):
                    top[sym.name] = sym
            self._top_symbols[res.module_name] = top

    def get_exports(
        self, module_name: str, _visited: set[str] | None = None
    ) -> dict[str, tuple[str, str | None]]:
        """Return public exports of ``module_name``.

        Maps ``exported_name -> (target_path, target_symbol)``. Respects ``__all__``
        when defined; otherwise exposes non-underscore top-level symbols and
        re-exported names from ``__init__.py``.
        """
        res = self._by_module.get(module_name)
        if res is None:
            return {}
        visited = set() if _visited is None else _visited
        if module_name in visited:
            return {}
        visited.add(module_name)

        available: dict[str, tuple[str, str | None]] = {}

        # 1. Symbols defined directly in the module.
        for name, sym in self._top_symbols.get(module_name, {}).items():
            available[name] = (res.path, sym.qualified_name)

        # 2. Names imported into the module (re-exports).
        for imp in res.imports:
            if imp.kind == "from" and imp.name == "*":
                base_mod = _resolve_relative_module(res, imp.level, imp.module)
                if base_mod and base_mod in self._by_module:
                    for exp_name, target in self.get_exports(base_mod, visited).items():
                        available.setdefault(exp_name, target)
            elif imp.kind == "from" and imp.name:
                bound = self._resolve_symbol_binding(res, imp, set())
                if bound is not None:
                    available[imp.local_name] = (bound[0], bound[2])

        if res.dunder_all is not None:
            return {k: available[k] for k in res.dunder_all if k in available}
        return {k: v for k, v in available.items() if not k.startswith("_")}

    def resolve_file(self, source: ParseResult) -> tuple[ResolvedImport, ...]:
        """Resolve every import in ``source``."""
        return tuple(self._resolve_one(source, imp) for imp in source.imports)

    def resolve_all(self) -> dict[str, tuple[ResolvedImport, ...]]:
        """Resolve imports for all parsed files keyed by relative file path."""
        return {res.path: self.resolve_file(res) for res in self._by_module.values()}

    def _resolve_one(self, source: ParseResult, imp: ParsedImport) -> ResolvedImport:
        if imp.kind == "import":
            mod = imp.module or ""
            target = self._by_module.get(mod)
            if target is not None:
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
            return ResolvedImport(
                source_path=source.path,
                source_module=source.module_name,
                raw=imp,
                is_external=True,
                resolution_method="external",
            )

        # `from ... import ...`
        base_mod = _resolve_relative_module(source, imp.level, imp.module)
        if base_mod is None:
            return ResolvedImport(
                source_path=source.path,
                source_module=source.module_name,
                raw=imp,
                is_external=True,
                resolution_method="external",
            )

        if imp.name == "*":
            target = self._by_module.get(base_mod)
            if target is not None:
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
            return ResolvedImport(
                source_path=source.path,
                source_module=source.module_name,
                raw=imp,
                is_external=True,
                resolution_method="external",
            )

        # Check if `from pkg import submod` refers to a submodule file in the repo.
        candidate_submod = f"{base_mod}.{imp.name}" if imp.name else base_mod
        submod_res = self._by_module.get(candidate_submod)
        if submod_res is not None:
            return ResolvedImport(
                source_path=source.path,
                source_module=source.module_name,
                raw=imp,
                is_external=False,
                target_path=submod_res.path,
                target_module=submod_res.module_name,
                target_symbol=None,
                is_reexport=False,
                resolution_method="import_map",
            )

        # Otherwise resolve inside `base_mod` (direct definition or __init__.py re-export).
        bound = self._resolve_symbol_binding(source, imp, set())
        if bound is not None:
            target_path, target_mod, target_sym, is_reexport = bound
            return ResolvedImport(
                source_path=source.path,
                source_module=source.module_name,
                raw=imp,
                is_external=False,
                target_path=target_path,
                target_module=target_mod,
                target_symbol=target_sym,
                is_reexport=is_reexport,
                resolution_method="reexport" if is_reexport else "import_map",
            )

        return ResolvedImport(
            source_path=source.path,
            source_module=source.module_name,
            raw=imp,
            is_external=True,
            resolution_method="external",
        )

    def _resolve_symbol_binding(
        self,
        source: ParseResult,
        imp: ParsedImport,
        visited: set[tuple[str, str]],
    ) -> tuple[str, str, str | None, bool] | None:
        """Resolve ``from base_mod import name`` to a target tuple.

        Returns ``(target_path, target_mod, target_sym, is_reexport)`` or ``None``.
        """
        base_mod = _resolve_relative_module(source, imp.level, imp.module)
        if base_mod is None or not imp.name:
            return None

        target_res = self._by_module.get(base_mod)
        if target_res is None:
            return None

        name = imp.name
        key = (base_mod, name)
        if key in visited:
            return (target_res.path, target_res.module_name, None, False)
        visited.add(key)

        # 1. Defined directly in `base_mod`.
        direct = self._top_symbols.get(base_mod, {}).get(name)
        if direct is not None:
            return (target_res.path, target_res.module_name, direct.qualified_name, False)

        # 2. If `base_mod` is a package (__init__.py), follow re-exports.
        if _is_package_file(target_res.path):
            # 2a. Explicit re-export: `from .x import name` or `from .x import orig as name`
            for inner_imp in target_res.imports:
                if (
                    inner_imp.kind == "from"
                    and inner_imp.name != "*"
                    and inner_imp.local_name == name
                ):
                    # Check if re-export points to a submodule directly
                    inner_base = _resolve_relative_module(
                        target_res, inner_imp.level, inner_imp.module
                    )
                    if inner_base and inner_imp.name:
                        sub_cand = f"{inner_base}.{inner_imp.name}"
                        if sub_cand in self._by_module:
                            sub_res = self._by_module[sub_cand]
                            return (sub_res.path, sub_res.module_name, None, True)
                    chained = self._resolve_symbol_binding(target_res, inner_imp, visited)
                    if chained is not None:
                        return (chained[0], chained[1], chained[2], True)

            # 2b. Wildcard re-export: `from .sub import *` (respects sub's __all__)
            for inner_imp in target_res.imports:
                if inner_imp.kind == "from" and inner_imp.name == "*":
                    inner_base = _resolve_relative_module(
                        target_res, inner_imp.level, inner_imp.module
                    )
                    if inner_base and inner_base in self._by_module:
                        exports = self.get_exports(inner_base)
                        if name in exports:
                            exp_path, exp_sym = exports[name]
                            exp_mod = next(
                                (m for m, r in self._by_module.items() if r.path == exp_path),
                                inner_base,
                            )
                            return (exp_path, exp_mod, exp_sym, True)

        # 3. Module exists in repo, name may be a module-level constant/variable not in symbols.
        return (target_res.path, target_res.module_name, None, False)

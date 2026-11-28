"""Call-site and name resolution with explicit provenance (spec section 4, step 13).

Resolves extracted ``ParsedCall`` sites to target symbols across a parsed repository:
  - ``local_scope``: same-file definitions (nested or module top-level)
  - ``import_map``: ``from pkg.mod import fn [as alias]``
  - ``module_attr``: ``import pkg.mod [as m]`` followed by ``m.fn()`` / ``pkg.mod.fn()``
  - ``reexport``: symbols imported through ``__init__.py`` or ``__all__`` re-exports
  - ``self_method``: ``self.method()`` / ``cls.method()`` on the enclosing class
  - ``inheritance``: ``self.method()`` / ``cls.method()`` / ``super().method()`` on a base class
  - ``textual``: unresolved name fallback (emits ``REFERENCES``, NEVER ``CALLS``)

Every ``CALLS`` edge is guaranteed to carry ``origin=EdgeOrigin.RESOLVER`` and a
non-textual ``ResolutionMethod``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from plumbline.db.models import EdgeOrigin, EdgeType, ResolutionMethod, SymbolKind
from plumbline.parser.base import ParsedCall, ParsedSymbol, ParseResult
from plumbline.parser.imports import ModuleResolver
from plumbline.parser.ts_imports import TypeScriptImportResolver

CONFIDENCE_LOCAL_SCOPE = 0.95
CONFIDENCE_IMPORT_MAP = 0.90
CONFIDENCE_MODULE_ATTR = 0.90
CONFIDENCE_REEXPORT = 0.85
CONFIDENCE_SELF_METHOD = 0.85
CONFIDENCE_INHERITANCE = 0.75
CONFIDENCE_TEXTUAL = 0.30

_MAX_TEXTUAL_MATCHES = 3

# Common Python builtins / container methods that should never create noisy textual REFERENCES.
_IGNORED_TEXTUAL_NAMES: frozenset[str] = frozenset(
    {
        "abs",
        "all",
        "any",
        "append",
        "bool",
        "bytes",
        "clear",
        "copy",
        "count",
        "dict",
        "enumerate",
        "extend",
        "filter",
        "float",
        "format",
        "get",
        "getattr",
        "hasattr",
        "hash",
        "id",
        "int",
        "isinstance",
        "issubclass",
        "items",
        "iter",
        "join",
        "keys",
        "len",
        "list",
        "lower",
        "map",
        "max",
        "min",
        "next",
        "open",
        "pop",
        "print",
        "range",
        "remove",
        "replace",
        "repr",
        "reversed",
        "round",
        "set",
        "setattr",
        "sorted",
        "split",
        "startswith",
        "endswith",
        "str",
        "strip",
        "sum",
        "super",
        "tuple",
        "type",
        "update",
        "upper",
        "values",
        "zip",
        # Common JS/TS builtins & standard library methods
        "add",
        "assign",
        "catch",
        "ceil",
        "clearTimeout",
        "concat",
        "delete",
        "endsWith",
        "entries",
        "error",
        "every",
        "fetch",
        "finally",
        "find",
        "flat",
        "flatMap",
        "floor",
        "forEach",
        "from",
        "has",
        "hasOwnProperty",
        "includes",
        "indexOf",
        "isArray",
        "log",
        "now",
        "parse",
        "push",
        "reduce",
        "reject",
        "resolve",
        "setTimeout",
        "shift",
        "slice",
        "some",
        "splice",
        "startsWith",
        "stringify",
        "then",
        "toLowerCase",
        "toString",
        "toUpperCase",
        "trim",
        "unshift",
        "valueOf",
        "warn",
    }
)


@dataclass(frozen=True, slots=True)
class ResolvedEdge:
    """A resolved graph edge between two symbol qualified names with full provenance."""

    source_symbol: str
    target_symbol: str
    edge_type: EdgeType
    origin: EdgeOrigin
    resolution_method: ResolutionMethod | None
    confidence: float
    evidence_path: str
    evidence_start: int
    evidence_end: int

    def __post_init__(self) -> None:
        if self.edge_type is EdgeType.CALLS and (
            self.origin is not EdgeOrigin.RESOLVER
            or self.resolution_method in (None, ResolutionMethod.TEXTUAL)
        ):
            raise ValueError("CALLS edges must have origin=resolver and a non-textual method")
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError("confidence must be within [0.0, 1.0]")
        if self.evidence_start < 1 or self.evidence_end < self.evidence_start:
            raise ValueError("evidence span must be 1-based with start <= end")


class CallResolver:
    """Resolves Python & TS/JS call sites into provenance-tagged ``ResolvedEdge`` records."""

    def __init__(
        self,
        results: Sequence[ParseResult],
        *,
        snapshot_root: Path | None = None,
    ) -> None:
        self._results: tuple[ParseResult, ...] = tuple(results)
        self._by_module: dict[str, ParseResult] = {r.module_name: r for r in results}
        py_results = [r for r in results if r.language == "python"]
        ts_results = [r for r in results if r.language in ("typescript", "javascript")]
        self._module_resolver = ModuleResolver(py_results)
        self._ts_resolver = (
            TypeScriptImportResolver(ts_results, snapshot_root=snapshot_root)
            if ts_results
            else None
        )

        self._symbols_by_qname: dict[str, ParsedSymbol] = {}
        self._children_by_parent: dict[str, dict[str, ParsedSymbol]] = defaultdict(dict)
        self._symbols_by_name: dict[str, list[ParsedSymbol]] = defaultdict(list)

        for res in results:
            for sym in res.symbols:
                self._symbols_by_qname[sym.qualified_name] = sym
                if sym.parent_qualified_name is not None:
                    self._children_by_parent[sym.parent_qualified_name][sym.name] = sym
                if sym.kind is not SymbolKind.MODULE:
                    self._symbols_by_name[sym.name].append(sym)

        # Per-module import bindings:
        #   symbol_bindings[mod][local_name] = (target_qname, is_reexport)
        #   module_bindings[mod][local_name] = target_module_name
        self._symbol_bindings: dict[str, dict[str, tuple[str, bool]]] = {}
        self._module_bindings: dict[str, dict[str, str]] = {}
        for res in results:
            sym_map: dict[str, tuple[str, bool]] = {}
            mod_map: dict[str, str] = {}
            resolved_list = (
                self._ts_resolver.resolve_file(res)
                if res.language in ("typescript", "javascript") and self._ts_resolver is not None
                else self._module_resolver.resolve_file(res)
            )
            for resolved in resolved_list:
                if resolved.is_external:
                    continue
                raw = resolved.raw
                if raw.kind == "import" and resolved.target_module:
                    if raw.alias:
                        mod_map[raw.alias] = resolved.target_module
                    elif raw.module:
                        # `import pkg.mod` allows calling `pkg.mod.fn()`
                        mod_map[raw.module] = resolved.target_module
                        top = raw.module.split(".", 1)[0]
                        if top in self._by_module:
                            mod_map.setdefault(top, top)
                elif raw.kind == "from":
                    if raw.name == "*" and resolved.target_module:
                        if (
                            res.language in ("typescript", "javascript")
                            and self._ts_resolver is not None
                            and resolved.target_path is not None
                        ):
                            for exp_name, (
                                _exp_path,
                                exp_sym,
                                is_reexp,
                            ) in self._ts_resolver.get_exports(resolved.target_path).items():
                                if exp_sym is not None:
                                    sym_map.setdefault(exp_name, (exp_sym, is_reexp))
                        else:
                            for exp_name, (_exp_path, exp_sym) in self._module_resolver.get_exports(
                                resolved.target_module
                            ).items():
                                if exp_sym is not None:
                                    is_reexp = not exp_sym.startswith(f"{resolved.target_module}.")
                                    sym_map.setdefault(exp_name, (exp_sym, is_reexp))
                    elif resolved.target_symbol is not None:
                        sym_map[raw.local_name] = (resolved.target_symbol, resolved.is_reexport)
                    elif resolved.target_module is not None:
                        mod_map[raw.local_name] = resolved.target_module
            self._symbol_bindings[res.module_name] = sym_map
            self._module_bindings[res.module_name] = mod_map

        # Resolved base classes per class qualified name:
        #   class_bases[cls_qname] = tuple of (base_cls_qname, resolution_method)
        self._class_bases: dict[str, tuple[tuple[str, ResolutionMethod], ...]] = {}
        for res in results:
            for sym in res.symbols:
                if sym.kind is SymbolKind.CLASS and sym.bases:
                    resolved_bases: list[tuple[str, ResolutionMethod]] = []
                    for base_expr in sym.bases:
                        base_match = self._resolve_class_ref(res.module_name, base_expr)
                        if base_match is not None and base_match[0] != sym.qualified_name:
                            resolved_bases.append(base_match)
                    if resolved_bases:
                        self._class_bases[sym.qualified_name] = tuple(resolved_bases)

    def resolve_extends(self) -> tuple[ResolvedEdge, ...]:
        """Return ``EXTENDS`` edges for every class whose base class resolves in the repo."""
        edges: list[ResolvedEdge] = []
        for res in self._results:
            for sym in res.symbols:
                if sym.kind is not SymbolKind.CLASS:
                    continue
                for base_qname, method in self._class_bases.get(sym.qualified_name, ()):
                    edges.append(
                        ResolvedEdge(
                            source_symbol=sym.qualified_name,
                            target_symbol=base_qname,
                            edge_type=EdgeType.EXTENDS,
                            origin=EdgeOrigin.RESOLVER,
                            resolution_method=method,
                            confidence=CONFIDENCE_LOCAL_SCOPE
                            if method is ResolutionMethod.LOCAL_SCOPE
                            else CONFIDENCE_IMPORT_MAP,
                            evidence_path=res.path,
                            evidence_start=sym.start_line,
                            evidence_end=sym.start_line,
                        )
                    )
        return tuple(edges)

    def _resolve_class_ref(
        self, module_name: str, expr: str
    ) -> tuple[str, ResolutionMethod] | None:
        if "." not in expr:
            local = self._children_by_parent.get(module_name, {}).get(expr)
            if local is not None and local.kind is SymbolKind.CLASS:
                return (local.qualified_name, ResolutionMethod.LOCAL_SCOPE)
            bound = self._symbol_bindings.get(module_name, {}).get(expr)
            if bound is not None:
                target_qname, is_reexport = bound
                sym = self._symbols_by_qname.get(target_qname)
                if sym is not None and sym.kind is SymbolKind.CLASS:
                    method = (
                        ResolutionMethod.REEXPORT if is_reexport else ResolutionMethod.IMPORT_MAP
                    )
                    return (sym.qualified_name, method)
            return None

        receiver, attr = expr.rsplit(".", 1)
        target_mod = self._module_bindings.get(module_name, {}).get(receiver)
        if target_mod is not None:
            direct = self._children_by_parent.get(target_mod, {}).get(attr)
            if direct is not None and direct.kind is SymbolKind.CLASS:
                return (direct.qualified_name, ResolutionMethod.MODULE_ATTR)
            exports = self._module_resolver.get_exports(target_mod)
            if attr in exports:
                _exp_path, exp_sym = exports[attr]
                if exp_sym is not None:
                    sym = self._symbols_by_qname.get(exp_sym)
                    if sym is not None and sym.kind is SymbolKind.CLASS:
                        return (sym.qualified_name, ResolutionMethod.REEXPORT)
        return None

    def _enclosing_class(self, enclosing_symbol: str) -> ParsedSymbol | None:
        scope: str | None = enclosing_symbol
        while scope:
            sym = self._symbols_by_qname.get(scope)
            if sym is None:
                return None
            if sym.kind is SymbolKind.CLASS:
                return sym
            scope = sym.parent_qualified_name
        return None

    def _lookup_inherited_method(self, cls_qname: str, method_name: str) -> ParsedSymbol | None:
        """Breadth-first lookup of ``method_name`` on base classes of ``cls_qname``."""
        visited: set[str] = {cls_qname}
        queue: list[str] = [b for b, _ in self._class_bases.get(cls_qname, ())]
        while queue:
            base_qname = queue.pop(0)
            if base_qname in visited:
                continue
            visited.add(base_qname)
            found = self._children_by_parent.get(base_qname, {}).get(method_name)
            if found is not None:
                return found
            for parent_qname, _ in self._class_bases.get(base_qname, ()):
                if parent_qname not in visited:
                    queue.append(parent_qname)
        return None

    def resolve_all(self) -> tuple[ResolvedEdge, ...]:
        """Resolve all call sites across every parsed file."""
        edges: list[ResolvedEdge] = []
        for res in self._results:
            edges.extend(self.resolve_file(res))
        return tuple(edges)

    def resolve_file(self, source: ParseResult) -> tuple[ResolvedEdge, ...]:
        """Resolve all call sites in ``source``."""
        edges: list[ResolvedEdge] = []
        for call in source.calls:
            edges.extend(self.resolve_call(source, call))
        return tuple(edges)

    def resolve_call(self, source: ParseResult, call: ParsedCall) -> list[ResolvedEdge]:
        """Resolve a single ``ParsedCall`` to zero or more provenance-tagged edges."""
        if call.receiver is None:
            resolved = self._resolve_bare_call(source, call)
            if resolved is not None:
                return [resolved]
        else:
            resolved = self._resolve_attr_call(source, call)
            if resolved is not None:
                return [resolved]
        return self._textual_fallback(source, call)

    def _make_call_edge(
        self,
        source: ParseResult,
        call: ParsedCall,
        target_qname: str,
        method: ResolutionMethod,
        confidence: float,
    ) -> ResolvedEdge:
        return ResolvedEdge(
            source_symbol=call.enclosing_symbol,
            target_symbol=target_qname,
            edge_type=EdgeType.CALLS,
            origin=EdgeOrigin.RESOLVER,
            resolution_method=method,
            confidence=confidence,
            evidence_path=source.path,
            evidence_start=call.start_line,
            evidence_end=call.end_line,
        )

    def _resolve_bare_call(self, source: ParseResult, call: ParsedCall) -> ResolvedEdge | None:
        name = call.callee_name

        # 1. Local scope: walk enclosing scopes up to the module level.
        scope = call.enclosing_symbol
        while scope:
            found = self._children_by_parent.get(scope, {}).get(name)
            if found is not None and found.qualified_name != call.enclosing_symbol:
                return self._make_call_edge(
                    source,
                    call,
                    found.qualified_name,
                    ResolutionMethod.LOCAL_SCOPE,
                    CONFIDENCE_LOCAL_SCOPE,
                )
            if scope == source.module_name:
                break
            parent_sym = self._symbols_by_qname.get(scope)
            scope = (parent_sym.parent_qualified_name or "") if parent_sym else ""

        # Check recursive self-call inside the same function at module/enclosing scope.
        enclosing_sym = self._symbols_by_qname.get(call.enclosing_symbol)
        if enclosing_sym is not None and enclosing_sym.name == name:
            return self._make_call_edge(
                source,
                call,
                enclosing_sym.qualified_name,
                ResolutionMethod.LOCAL_SCOPE,
                CONFIDENCE_LOCAL_SCOPE,
            )

        # 2. Imported symbol binding (`from pkg.mod import fn [as alias]` or re-export).
        bound = self._symbol_bindings.get(source.module_name, {}).get(name)
        if bound is not None:
            target_qname, is_reexport = bound
            if target_qname in self._symbols_by_qname:
                method = ResolutionMethod.REEXPORT if is_reexport else ResolutionMethod.IMPORT_MAP
                conf = CONFIDENCE_REEXPORT if is_reexport else CONFIDENCE_IMPORT_MAP
                return self._make_call_edge(source, call, target_qname, method, conf)

        return None

    def _resolve_attr_call(self, source: ParseResult, call: ParsedCall) -> ResolvedEdge | None:
        receiver = call.receiver
        if receiver is None:
            return None
        attr = call.callee_name

        # 0. `self`/`cls`/`this` method calls and `super()`/`super` inherited calls.
        if receiver in ("self", "cls", "this"):
            cls_sym = self._enclosing_class(call.enclosing_symbol)
            if cls_sym is not None:
                own_method = self._children_by_parent.get(cls_sym.qualified_name, {}).get(attr)
                if own_method is not None:
                    return self._make_call_edge(
                        source,
                        call,
                        own_method.qualified_name,
                        ResolutionMethod.SELF_METHOD,
                        CONFIDENCE_SELF_METHOD,
                    )
                inherited = self._lookup_inherited_method(cls_sym.qualified_name, attr)
                if inherited is not None:
                    return self._make_call_edge(
                        source,
                        call,
                        inherited.qualified_name,
                        ResolutionMethod.INHERITANCE,
                        CONFIDENCE_INHERITANCE,
                    )
        elif receiver in ("super", "super()") or receiver.startswith("super("):
            cls_sym = self._enclosing_class(call.enclosing_symbol)
            if cls_sym is not None:
                inherited = self._lookup_inherited_method(cls_sym.qualified_name, attr)
                if inherited is not None:
                    return self._make_call_edge(
                        source,
                        call,
                        inherited.qualified_name,
                        ResolutionMethod.INHERITANCE,
                        CONFIDENCE_INHERITANCE,
                    )

        # 1. Module attribute call (`m.fn()`, `pkg.mod.fn()`, TS namespace `ns.fn()`).
        target_mod = self._module_bindings.get(source.module_name, {}).get(receiver)
        if target_mod is not None:
            direct = self._children_by_parent.get(target_mod, {}).get(attr)
            if direct is not None:
                return self._make_call_edge(
                    source,
                    call,
                    direct.qualified_name,
                    ResolutionMethod.MODULE_ATTR,
                    CONFIDENCE_MODULE_ATTR,
                )
            # Check package/barrel re-exports (`pkg.reexported_fn()` or `import * as ns`).
            if (
                source.language in ("typescript", "javascript")
                and self._ts_resolver is not None
                and target_mod in self._by_module
            ):
                ts_exports = self._ts_resolver.get_exports(self._by_module[target_mod].path)
                if attr in ts_exports:
                    _exp_path, exp_sym, is_reexp = ts_exports[attr]
                    if exp_sym is not None and exp_sym in self._symbols_by_qname:
                        method = (
                            ResolutionMethod.REEXPORT if is_reexp else ResolutionMethod.MODULE_ATTR
                        )
                        conf = CONFIDENCE_REEXPORT if is_reexp else CONFIDENCE_MODULE_ATTR
                        return self._make_call_edge(source, call, exp_sym, method, conf)
            else:
                exports = self._module_resolver.get_exports(target_mod)
                if attr in exports:
                    _exp_path, exp_sym = exports[attr]
                    if exp_sym is not None and exp_sym in self._symbols_by_qname:
                        return self._make_call_edge(
                            source,
                            call,
                            exp_sym,
                            ResolutionMethod.REEXPORT,
                            CONFIDENCE_REEXPORT,
                        )

        # 2. Static/class method call on a class visible in local scope or imports (`Cls.create()`).
        local_cls = self._children_by_parent.get(source.module_name, {}).get(receiver)
        if local_cls is not None and local_cls.kind is SymbolKind.CLASS:
            method_sym = self._children_by_parent.get(local_cls.qualified_name, {}).get(attr)
            if method_sym is not None:
                return self._make_call_edge(
                    source,
                    call,
                    method_sym.qualified_name,
                    ResolutionMethod.LOCAL_SCOPE,
                    CONFIDENCE_LOCAL_SCOPE,
                )
            inherited = self._lookup_inherited_method(local_cls.qualified_name, attr)
            if inherited is not None:
                return self._make_call_edge(
                    source,
                    call,
                    inherited.qualified_name,
                    ResolutionMethod.INHERITANCE,
                    CONFIDENCE_INHERITANCE,
                )

        imported_cls = self._symbol_bindings.get(source.module_name, {}).get(receiver)
        if imported_cls is not None:
            cls_qname, is_reexport = imported_cls
            cls_sym = self._symbols_by_qname.get(cls_qname)
            if cls_sym is not None and cls_sym.kind is SymbolKind.CLASS:
                method_sym = self._children_by_parent.get(cls_sym.qualified_name, {}).get(attr)
                if method_sym is not None:
                    method = (
                        ResolutionMethod.REEXPORT if is_reexport else ResolutionMethod.IMPORT_MAP
                    )
                    conf = CONFIDENCE_REEXPORT if is_reexport else CONFIDENCE_IMPORT_MAP
                    return self._make_call_edge(
                        source, call, method_sym.qualified_name, method, conf
                    )
                inherited = self._lookup_inherited_method(cls_sym.qualified_name, attr)
                if inherited is not None:
                    return self._make_call_edge(
                        source,
                        call,
                        inherited.qualified_name,
                        ResolutionMethod.INHERITANCE,
                        CONFIDENCE_INHERITANCE,
                    )

        return None

    def _textual_fallback(self, source: ParseResult, call: ParsedCall) -> list[ResolvedEdge]:
        """Emit weak ``REFERENCES`` edges for unresolved calls matching known symbol names."""
        name = call.callee_name
        if name in _IGNORED_TEXTUAL_NAMES or (name.startswith("__") and name.endswith("__")):
            return []
        candidates = [
            sym
            for sym in self._symbols_by_name.get(name, ())
            if sym.qualified_name != call.enclosing_symbol
        ]
        if not candidates or len(candidates) > _MAX_TEXTUAL_MATCHES:
            return []
        return [
            ResolvedEdge(
                source_symbol=call.enclosing_symbol,
                target_symbol=sym.qualified_name,
                edge_type=EdgeType.REFERENCES,
                origin=EdgeOrigin.HEURISTIC,
                resolution_method=ResolutionMethod.TEXTUAL,
                confidence=CONFIDENCE_TEXTUAL,
                evidence_path=source.path,
                evidence_start=call.start_line,
                evidence_end=call.end_line,
            )
            for sym in sorted(candidates, key=lambda s: s.qualified_name)
        ]

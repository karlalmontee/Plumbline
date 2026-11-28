"""Tree-sitter TypeScript and JavaScript parser adapters (step 43).

Extracts module symbols, functions (declarations and top-level arrow/function expressions),
classes, methods, heritage bases, imports, and exports/re-exports from ``.ts``, ``.tsx``,
``.mts``, ``.cts``, ``.js``, ``.jsx``, ``.mjs``, and ``.cjs`` files.
"""

from __future__ import annotations

import tree_sitter_javascript as tsjs
import tree_sitter_typescript as tsts
from tree_sitter import Language, Node, Parser

from plumbline.db.models import ParseStatus, SymbolKind
from plumbline.parser.base import (
    ParsedCall,
    ParsedExport,
    ParsedImport,
    ParsedSymbol,
    ParseResult,
)

_TS_LANGUAGE = Language(tsts.language_typescript())
_TSX_LANGUAGE = Language(tsts.language_tsx())
_JS_LANGUAGE = Language(tsjs.language())

_STRIP_EXTENSIONS: tuple[str, ...] = (
    ".tsx",
    ".ts",
    ".mts",
    ".cts",
    ".jsx",
    ".js",
    ".mjs",
    ".cjs",
)

_BRANCH_NODE_TYPES: frozenset[str] = frozenset(
    {
        "if_statement",
        "for_statement",
        "for_in_statement",
        "while_statement",
        "do_statement",
        "switch_case",
        "catch_clause",
        "ternary_expression",
    }
)


def ts_module_name_from_path(rel_path: str) -> str:
    """Convert a POSIX relative TS/JS path into a dotted module identifier."""
    clean = rel_path.replace("\\", "/").lstrip("./")
    for ext in _STRIP_EXTENSIONS:
        if clean.endswith(ext):
            clean = clean[: -len(ext)]
            break
    if clean.endswith("/index"):
        clean = clean[: -len("/index")]
    elif clean == "index":
        clean = "index"
    parts = [p for p in clean.split("/") if p]
    return ".".join(parts) if parts else "index"


def _node_text(source: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _strip_quotes(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"', "`"):
        return s[1:-1]
    return s


def _count_branches(node: Node) -> int:
    count = 0
    stack = list(node.children)
    while stack:
        cur = stack.pop()
        if cur.type in _BRANCH_NODE_TYPES:
            count += 1
        stack.extend(cur.children)
    return count


def _count_syntax_errors(root: Node) -> int:
    errors = 0
    stack = [root]
    while stack:
        cur = stack.pop()
        if cur.type == "ERROR" or cur.is_missing:
            errors += 1
            continue
        if cur.has_error:
            stack.extend(cur.children)
    return errors


def _leading_jsdoc(source: bytes, node: Node) -> str | None:
    prev = node.prev_sibling
    if prev is not None and prev.type == "comment":
        text = _node_text(source, prev).strip()
        if text.startswith("/**") and text.endswith("*/"):
            return text[3:-2].strip()
    return None


def _extract_signature(source: bytes, node: Node) -> str | None:
    body = node.child_by_field_name("body")
    end_byte = body.start_byte if body is not None else node.end_byte
    sig = source[node.start_byte : end_byte].decode("utf-8", errors="replace").strip()
    return " ".join(sig.split()) if sig else None


def _is_async_node(source: bytes, node: Node) -> bool:
    for child in node.children:
        if child.type == "async" or _node_text(source, child) == "async":
            return True
        if child.type in ("function", "identifier", "property_identifier", "formal_parameters"):
            break
    return False


def _extract_class_bases(source: bytes, class_node: Node) -> tuple[str, ...]:
    bases: list[str] = []
    for child in class_node.children:
        if child.type == "class_heritage":
            for hchild in child.children:
                if hchild.type in ("extends_clause", "implements_clause"):
                    for sub in hchild.children:
                        if sub.type in (
                            "identifier",
                            "type_identifier",
                            "member_expression",
                            "generic_type",
                        ):
                            text = _node_text(source, sub).strip()
                            if text and text not in bases:
                                bases.append(text)
                elif hchild.type in ("identifier", "member_expression"):
                    text = _node_text(source, hchild).strip()
                    if text and text not in bases:
                        bases.append(text)
    return tuple(bases)


def _collect_ts_calls(
    node: Node,
    source: bytes,
    enclosing_symbol: str,
    calls_out: list[ParsedCall],
) -> None:
    """Recursively collect call_expression and new_expression sites inside a TS/JS node."""
    # Do not descend into nested class or function declarations that have their own symbol scope
    nested_scope_types = {
        "function_declaration",
        "generator_function_declaration",
        "class_declaration",
        "abstract_class_declaration",
        "method_definition",
    }
    stack: list[Node] = list(reversed(node.children))
    while stack:
        cur = stack.pop()
        ctype = cur.type
        if ctype in nested_scope_types:
            continue

        if ctype in ("call_expression", "new_expression"):
            target_node = (
                cur.child_by_field_name("function")
                if ctype == "call_expression"
                else cur.child_by_field_name("constructor")
            )
            if target_node is not None:
                start_line = cur.start_point.row + 1
                end_line = cur.end_point.row + 1
                if target_node.type == "identifier":
                    name = _node_text(source, target_node).strip()
                    if name:
                        calls_out.append(
                            ParsedCall(
                                callee_expr=name,
                                callee_name=name,
                                receiver=None,
                                enclosing_symbol=enclosing_symbol,
                                start_line=start_line,
                                end_line=end_line,
                            )
                        )
                elif target_node.type == "member_expression":
                    obj_node = target_node.child_by_field_name("object")
                    prop_node = target_node.child_by_field_name("property")
                    receiver = _node_text(source, obj_node).strip()
                    attr_name = _node_text(source, prop_node).strip()
                    if receiver and attr_name:
                        calls_out.append(
                            ParsedCall(
                                callee_expr=f"{receiver}.{attr_name}",
                                callee_name=attr_name,
                                receiver=receiver,
                                enclosing_symbol=enclosing_symbol,
                                start_line=start_line,
                                end_line=end_line,
                            )
                        )

        if cur.children:
            stack.extend(reversed(cur.children))


class _ECMAScriptTreeSitterParser:
    """Shared Tree-sitter parser for TypeScript, TSX, JavaScript, and JSX."""

    def __init__(self, canonical_language: str) -> None:
        self._language = canonical_language
        self._ts_parser = Parser(_TS_LANGUAGE)
        self._tsx_parser = Parser(_TSX_LANGUAGE)
        self._js_parser = Parser(_JS_LANGUAGE)

    @property
    def language(self) -> str:
        return self._language

    def _select_parser(self, path: str) -> Parser:
        lower = path.lower()
        if self._language == "javascript" or lower.endswith((".js", ".jsx", ".mjs", ".cjs")):
            return self._js_parser
        if lower.endswith(".tsx"):
            return self._tsx_parser
        return self._ts_parser

    def parse(self, path: str, source: bytes) -> ParseResult:
        parser = self._select_parser(path)
        tree = parser.parse(source)
        root = tree.root_node

        mod_name = ts_module_name_from_path(path)
        line_count = max(1, source.count(b"\n") + (0 if source.endswith(b"\n") else 1))
        if not source:
            line_count = 0

        symbols: list[ParsedSymbol] = [
            ParsedSymbol(
                name=mod_name.rsplit(".", 1)[-1],
                qualified_name=mod_name,
                kind=SymbolKind.MODULE,
                start_line=1,
                end_line=max(1, line_count),
            )
        ]
        imports: list[ParsedImport] = []
        exports: list[ParsedExport] = []
        calls: list[ParsedCall] = []

        self._walk_top_level(root, source, mod_name, symbols, imports, exports, calls)

        error_count = _count_syntax_errors(root) if root.has_error else 0
        has_errors = error_count > 0
        if has_errors and len(symbols) <= 1 and not imports and not exports:
            status = ParseStatus.FAILED
        elif has_errors:
            status = ParseStatus.PARTIAL
        else:
            status = ParseStatus.OK

        return ParseResult(
            path=path,
            language=self._language,
            module_name=mod_name,
            symbols=tuple(symbols),
            imports=tuple(imports),
            exports=tuple(exports),
            calls=tuple(calls),
            has_errors=has_errors,
            parse_status=status,
            line_count=line_count,
            error_count=error_count,
        )

    def _walk_top_level(
        self,
        root: Node,
        source: bytes,
        mod_name: str,
        symbols: list[ParsedSymbol],
        imports: list[ParsedImport],
        exports: list[ParsedExport],
        calls: list[ParsedCall],
    ) -> None:
        for child in root.children:
            ctype = child.type
            if ctype == "import_statement":
                self._extract_import(child, source, imports)
            elif ctype == "export_statement":
                self._extract_export(child, source, mod_name, symbols, imports, exports, calls)
            elif ctype in ("function_declaration", "generator_function_declaration"):
                self._extract_function(child, source, mod_name, symbols, calls, doc_node=child)
            elif ctype in ("class_declaration", "abstract_class_declaration"):
                self._extract_class(child, source, mod_name, symbols, calls, doc_node=child)
            elif ctype in ("lexical_declaration", "variable_declaration"):
                self._extract_variable_functions(
                    child, source, mod_name, symbols, calls, doc_node=child
                )
            else:
                _collect_ts_calls(child, source, mod_name, calls)

    def _extract_import(
        self,
        node: Node,
        source: bytes,
        imports: list[ParsedImport],
    ) -> None:
        src_node = node.child_by_field_name("source")
        if src_node is None:
            return
        specifier = _strip_quotes(_node_text(source, src_node))
        if not specifier:
            return
        start_line = node.start_point.row + 1
        end_line = node.end_point.row + 1

        clause: Node | None = None
        for ch in node.children:
            if ch.type == "import_clause":
                clause = ch
                break

        if clause is None:
            # Side-effect import: `import "./polyfill";`
            imports.append(
                ParsedImport(
                    kind="import",
                    module=specifier,
                    name=None,
                    start_line=start_line,
                    end_line=end_line,
                )
            )
            return

        for part in clause.children:
            ptype = part.type
            if ptype == "identifier":
                # Default import: `import Foo from "./foo";`
                local = _node_text(source, part).strip()
                imports.append(
                    ParsedImport(
                        kind="from",
                        module=specifier,
                        name="default",
                        alias=local,
                        start_line=start_line,
                        end_line=end_line,
                    )
                )
            elif ptype == "namespace_import":
                # Namespace import: `import * as ns from "./foo";`
                alias_node = next((c for c in part.children if c.type == "identifier"), None)
                imports.append(
                    ParsedImport(
                        kind="import",
                        module=specifier,
                        name="*",
                        alias=_node_text(source, alias_node).strip() or None,
                        start_line=start_line,
                        end_line=end_line,
                    )
                )
            elif ptype == "named_imports":
                for spec in part.children:
                    if spec.type != "import_specifier":
                        continue
                    name_node = spec.child_by_field_name("name")
                    alias_node = spec.child_by_field_name("alias")
                    imp_name = _node_text(source, name_node).strip()
                    alias = _node_text(source, alias_node).strip() or None
                    if imp_name:
                        imports.append(
                            ParsedImport(
                                kind="from",
                                module=specifier,
                                name=imp_name,
                                alias=alias,
                                start_line=spec.start_point.row + 1,
                                end_line=spec.end_point.row + 1,
                            )
                        )

    def _extract_export(
        self,
        node: Node,
        source: bytes,
        mod_name: str,
        symbols: list[ParsedSymbol],
        imports: list[ParsedImport],
        exports: list[ParsedExport],
        calls: list[ParsedCall],
    ) -> None:
        start_line = node.start_point.row + 1
        end_line = node.end_point.row + 1
        src_node = node.child_by_field_name("source")
        reexport_source = _strip_quotes(_node_text(source, src_node)) if src_node else None
        is_default = any(_node_text(source, ch) == "default" for ch in node.children)

        # Wildcard re-export: `export * from "./mod";` or `export * as ns from "./mod";`
        has_star = any(ch.type == "*" or _node_text(source, ch) == "*" for ch in node.children)
        if reexport_source and has_star:
            ns_node = next(
                (ch for ch in node.children if ch.type == "namespace_export"),
                None,
            )
            alias = None
            if ns_node is not None:
                id_node = next((c for c in ns_node.children if c.type == "identifier"), None)
                alias = _node_text(source, id_node).strip() or None
            exports.append(
                ParsedExport(
                    name=alias or "*",
                    local_name=None,
                    source=reexport_source,
                    is_wildcard=(alias is None),
                    start_line=start_line,
                    end_line=end_line,
                )
            )
            imports.append(
                ParsedImport(
                    kind="from",
                    module=reexport_source,
                    name="*",
                    alias=alias,
                    start_line=start_line,
                    end_line=end_line,
                )
            )
            return

        # Export clause: `export { a, b as c }` or `export { a, b as c } from "./mod"`
        for ch in node.children:
            if ch.type == "export_clause":
                for spec in ch.children:
                    if spec.type != "export_specifier":
                        continue
                    orig_node = spec.child_by_field_name("name")
                    alias_node = spec.child_by_field_name("alias")
                    orig_name = _node_text(source, orig_node).strip()
                    exported_name = _node_text(source, alias_node).strip() or orig_name
                    if not orig_name:
                        continue
                    exports.append(
                        ParsedExport(
                            name=exported_name,
                            local_name=orig_name,
                            source=reexport_source,
                            is_default=(exported_name == "default"),
                            start_line=spec.start_point.row + 1,
                            end_line=spec.end_point.row + 1,
                        )
                    )
                    if reexport_source:
                        imports.append(
                            ParsedImport(
                                kind="from",
                                module=reexport_source,
                                name=orig_name,
                                alias=exported_name if exported_name != orig_name else None,
                                start_line=spec.start_point.row + 1,
                                end_line=spec.end_point.row + 1,
                            )
                        )
                return

        # Exported declaration: `export function ...`, `export class ...`, `export const ...`
        decl = node.child_by_field_name("declaration")
        if decl is None:
            decl = next(
                (
                    ch
                    for ch in node.children
                    if ch.type
                    in (
                        "function_declaration",
                        "generator_function_declaration",
                        "class_declaration",
                        "abstract_class_declaration",
                        "lexical_declaration",
                        "variable_declaration",
                    )
                ),
                None,
            )

        if decl is not None:
            before = len(symbols)
            if decl.type in ("function_declaration", "generator_function_declaration"):
                self._extract_function(decl, source, mod_name, symbols, calls, doc_node=node)
            elif decl.type in ("class_declaration", "abstract_class_declaration"):
                self._extract_class(decl, source, mod_name, symbols, calls, doc_node=node)
            elif decl.type in ("lexical_declaration", "variable_declaration"):
                self._extract_variable_functions(
                    decl, source, mod_name, symbols, calls, doc_node=node
                )

            for sym in symbols[before:]:
                if sym.parent_qualified_name == mod_name:
                    exports.append(
                        ParsedExport(
                            name="default" if is_default else sym.name,
                            local_name=sym.name,
                            source=None,
                            is_default=is_default,
                            start_line=start_line,
                            end_line=end_line,
                        )
                    )
            return

        # `export default someIdentifier;`
        if is_default:
            val_node = node.child_by_field_name("value")
            if val_node is None:
                val_node = next((ch for ch in node.children if ch.type == "identifier"), None)
            local = _node_text(source, val_node).strip() or None
            if local:
                exports.append(
                    ParsedExport(
                        name="default",
                        local_name=local,
                        source=None,
                        is_default=True,
                        start_line=start_line,
                        end_line=end_line,
                    )
                )

    def _extract_function(
        self,
        node: Node,
        source: bytes,
        mod_name: str,
        symbols: list[ParsedSymbol],
        calls: list[ParsedCall],
        *,
        doc_node: Node,
    ) -> None:
        name_node = node.child_by_field_name("name")
        name = _node_text(source, name_node).strip()
        if not name:
            return
        qname = f"{mod_name}.{name}"
        symbols.append(
            ParsedSymbol(
                name=name,
                qualified_name=qname,
                kind=SymbolKind.FUNCTION,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
                signature=_extract_signature(source, node),
                docstring=_leading_jsdoc(source, doc_node),
                is_async=_is_async_node(source, node),
                parent_qualified_name=mod_name,
                branch_count=_count_branches(node),
            )
        )
        body = node.child_by_field_name("body")
        if body is not None:
            _collect_ts_calls(body, source, qname, calls)

    def _extract_variable_functions(
        self,
        decl: Node,
        source: bytes,
        mod_name: str,
        symbols: list[ParsedSymbol],
        calls: list[ParsedCall],
        *,
        doc_node: Node,
    ) -> None:
        for child in decl.children:
            if child.type != "variable_declarator":
                continue
            name_node = child.child_by_field_name("name")
            value_node = child.child_by_field_name("value")
            if name_node is None or value_node is None:
                continue
            if value_node.type not in ("arrow_function", "function_expression", "function"):
                _collect_ts_calls(value_node, source, mod_name, calls)
                continue
            name = _node_text(source, name_node).strip()
            if not name:
                continue
            qname = f"{mod_name}.{name}"
            symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=qname,
                    kind=SymbolKind.FUNCTION,
                    start_line=decl.start_point.row + 1,
                    end_line=decl.end_point.row + 1,
                    signature=_extract_signature(source, value_node),
                    docstring=_leading_jsdoc(source, doc_node),
                    is_async=_is_async_node(source, value_node),
                    parent_qualified_name=mod_name,
                    branch_count=_count_branches(value_node),
                )
            )
            body = value_node.child_by_field_name("body")
            if body is not None:
                _collect_ts_calls(body, source, qname, calls)

    def _extract_class(
        self,
        node: Node,
        source: bytes,
        mod_name: str,
        symbols: list[ParsedSymbol],
        calls: list[ParsedCall],
        *,
        doc_node: Node,
    ) -> None:
        name_node = node.child_by_field_name("name")
        name = _node_text(source, name_node).strip()
        if not name:
            return
        class_qname = f"{mod_name}.{name}"
        symbols.append(
            ParsedSymbol(
                name=name,
                qualified_name=class_qname,
                kind=SymbolKind.CLASS,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
                signature=_extract_signature(source, node),
                docstring=_leading_jsdoc(source, doc_node),
                bases=_extract_class_bases(source, node),
                parent_qualified_name=mod_name,
            )
        )

        body = node.child_by_field_name("body")
        if body is None:
            return
        for member in body.children:
            if member.type == "method_definition":
                mname_node = member.child_by_field_name("name")
                mname = _node_text(source, mname_node).strip()
                if not mname:
                    continue
                mqname = f"{class_qname}.{mname}"
                symbols.append(
                    ParsedSymbol(
                        name=mname,
                        qualified_name=mqname,
                        kind=SymbolKind.METHOD,
                        start_line=member.start_point.row + 1,
                        end_line=member.end_point.row + 1,
                        signature=_extract_signature(source, member),
                        docstring=_leading_jsdoc(source, member),
                        is_async=_is_async_node(source, member),
                        parent_qualified_name=class_qname,
                        branch_count=_count_branches(member),
                    )
                )
                mbody = member.child_by_field_name("body")
                if mbody is not None:
                    _collect_ts_calls(mbody, source, mqname, calls)


class TypeScriptTreeSitterParser(_ECMAScriptTreeSitterParser):
    """Tree-sitter parser adapter for TypeScript (.ts, .tsx, .mts, .cts)."""

    def __init__(self) -> None:
        super().__init__("typescript")


class JavaScriptTreeSitterParser(_ECMAScriptTreeSitterParser):
    """Tree-sitter parser adapter for JavaScript (.js, .jsx, .mjs, .cjs)."""

    def __init__(self) -> None:
        super().__init__("javascript")

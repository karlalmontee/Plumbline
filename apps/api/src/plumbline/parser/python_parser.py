"""Tree-sitter Python symbol extractor (spec section 4, prompt step 10).

Parses Python source bytes as pure data (never imports or executes repository code).
Extracts module, class, function, async function, method, nested function and decorator metadata
with qualified names and 1-based inclusive line spans.
"""

from __future__ import annotations

import inspect
import re

import tree_sitter
import tree_sitter_python

from plumbline.db.models import ParseStatus, SymbolKind
from plumbline.parser.base import ParsedCall, ParsedImport, ParsedRoute, ParsedSymbol, ParseResult
from plumbline.parser.routes import extract_routes

_PY_LANGUAGE = tree_sitter.Language(tree_sitter_python.language())
_STRING_PREFIX_RE = re.compile(r"^[rRuUbBfF]{0,2}")
_BRANCH_NODE_TYPES: frozenset[str] = frozenset(
    {
        "if_statement",
        "elif_clause",
        "for_statement",
        "while_statement",
        "except_clause",
        "with_statement",
        "conditional_expression",
        "boolean_operator",
        "case_clause",
        "if_clause",
    }
)


def _count_branch_nodes(body: tree_sitter.Node | None) -> int:
    """Count branch-like AST nodes inside a function/method body (complexity proxy).

    Does not descend into nested ``function_definition`` or ``class_definition`` blocks so each
    nested symbol tracks its own branch count without double-counting.
    """
    if body is None:
        return 0
    count = 0
    stack: list[tree_sitter.Node] = list(body.named_children)
    while stack:
        node = stack.pop()
        if node.type in ("function_definition", "class_definition"):
            continue
        if node.type in _BRANCH_NODE_TYPES:
            count += 1
        stack.extend(node.named_children)
    return count


def module_name_from_path(rel_path: str) -> str:
    """Convert a relative POSIX Python file path to a dotted module name."""
    cleaned = rel_path.strip("/")
    for suffix in (".py", ".pyi"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)]
            break
    parts = [p for p in cleaned.split("/") if p]
    if len(parts) > 1 and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else "__main__"


def _node_text(node: tree_sitter.Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _unquote_string_literal(raw: str) -> str | None:
    """Strip Python string literal prefix and quotes without executing or evaluating code."""
    stripped = _STRING_PREFIX_RE.sub("", raw.strip(), count=1)
    for quote in ('"""', "'''", '"', "'"):
        if (
            stripped.startswith(quote)
            and stripped.endswith(quote)
            and len(stripped) >= 2 * len(quote)
        ):
            inner = stripped[len(quote) : -len(quote)]
            return inspect.cleandoc(inner)
    return None


def _extract_docstring(body: tree_sitter.Node | None, source: bytes) -> str | None:
    if body is None:
        return None
    for child in body.named_children:
        if child.type == "comment":
            continue
        if child.type == "expression_statement" and child.named_child_count == 1:
            expr = child.named_children[0]
            if expr.type == "string":
                return _unquote_string_literal(_node_text(expr, source))
        break
    return None


def _extract_signature(defn: tree_sitter.Node, body: tree_sitter.Node | None, source: bytes) -> str:
    end_byte = body.start_byte if body is not None else defn.end_byte
    header = source[defn.start_byte : end_byte].decode("utf-8", errors="replace").strip()
    # Collapse multiline signatures into a single clean line.
    return re.sub(r"\s+", " ", header)


def _is_async_function(node: tree_sitter.Node) -> bool:
    for child in node.children:
        if child.type == "async":
            return True
        if child.type == "def":
            return False
    return False


def _line_span(node: tree_sitter.Node) -> tuple[int, int]:
    """Return 1-based inclusive (start_line, end_line) for a Tree-sitter node."""
    start_line = node.start_point.row + 1
    end_row, end_col = node.end_point.row, node.end_point.column
    # If the node ends at column 0 of the next line (trailing newline), step back one line.
    end_line = end_row if end_col == 0 and end_row > node.start_point.row else end_row + 1
    return start_line, max(start_line, end_line)


def _count_syntax_errors(root: tree_sitter.Node) -> int:
    """Iteratively count Tree-sitter ERROR and MISSING nodes in the tree."""
    if not root.has_error:
        return 0
    count = 0
    stack: list[tree_sitter.Node] = [root]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            count += 1
        if node.has_error:
            stack.extend(node.children)
    return count


def _has_valid_top_level_statement(root: tree_sitter.Node) -> bool:
    return any(
        child.type not in ("ERROR", "comment") and not child.has_error and not child.is_missing
        for child in root.named_children
    )


class PythonTreeSitterParser:
    """Tree-sitter parser adapter for Python source files."""

    @property
    def language(self) -> str:
        return "python"

    def parse(self, path: str, source: bytes) -> ParseResult:
        mod_name = module_name_from_path(path)
        line_count = len(source.splitlines())
        try:
            return self._parse_impl(path, mod_name, source, line_count)
        except Exception as exc:
            return ParseResult(
                path=path,
                language=self.language,
                module_name=mod_name,
                symbols=(),
                imports=(),
                dunder_all=None,
                has_errors=True,
                parse_status=ParseStatus.FAILED,
                line_count=line_count,
                error_count=1,
                error_message=f"{type(exc).__name__}: {exc}",
            )

    def _parse_impl(self, path: str, mod_name: str, source: bytes, line_count: int) -> ParseResult:
        parser = tree_sitter.Parser(_PY_LANGUAGE)
        tree = parser.parse(source)
        root = tree.root_node

        total_lines = max(1, line_count)
        symbols: list[ParsedSymbol] = [
            ParsedSymbol(
                name=mod_name.rsplit(".", 1)[-1],
                qualified_name=mod_name,
                kind=SymbolKind.MODULE,
                start_line=1,
                end_line=total_lines,
                docstring=_extract_docstring(root, source),
            )
        ]
        imports: list[ParsedImport] = []
        calls: list[ParsedCall] = []
        dunder_all = _extract_dunder_all(root, source)

        self._walk_container(
            container=root,
            source=source,
            scope_parts=[mod_name],
            enclosing_kind=SymbolKind.MODULE,
            out=symbols,
            imports_out=imports,
            calls_out=calls,
        )

        routes: tuple[ParsedRoute, ...] = ()
        unsupported_frameworks: tuple[str, ...] = ()

        error_count = _count_syntax_errors(root)
        has_errors = bool(root.has_error) or error_count > 0
        if not has_errors:
            parse_status = ParseStatus.OK
            routes, unsupported_frameworks = extract_routes(imports, symbols)
        elif len(symbols) > 1 or len(imports) > 0 or _has_valid_top_level_statement(root):
            parse_status = ParseStatus.PARTIAL
            routes, unsupported_frameworks = extract_routes(imports, symbols)
        else:
            parse_status = ParseStatus.FAILED
            symbols = []
            imports = []
            calls = []
            dunder_all = None

        return ParseResult(
            path=path,
            language=self.language,
            module_name=mod_name,
            symbols=tuple(symbols),
            imports=tuple(imports),
            calls=tuple(calls),
            routes=routes,
            unsupported_frameworks=unsupported_frameworks,
            dunder_all=dunder_all,
            has_errors=has_errors,
            parse_status=parse_status,
            line_count=line_count,
            error_count=error_count,
        )

    def _walk_container(
        self,
        container: tree_sitter.Node,
        source: bytes,
        scope_parts: list[str],
        enclosing_kind: SymbolKind,
        out: list[ParsedSymbol],
        imports_out: list[ParsedImport],
        calls_out: list[ParsedCall],
    ) -> None:
        enclosing_qname = ".".join(scope_parts)
        for child in container.named_children:
            if child.type == "import_statement":
                imports_out.extend(_extract_import_statement(child, source))
            elif child.type == "import_from_statement":
                imports_out.extend(_extract_import_from_statement(child, source))
            elif child.type == "decorated_definition":
                self._handle_decorated(
                    child, source, scope_parts, enclosing_kind, out, imports_out, calls_out
                )
            elif child.type == "class_definition":
                self._handle_class(
                    child, child, (), source, scope_parts, out, imports_out, calls_out
                )
            elif child.type == "function_definition":
                self._handle_function(
                    child,
                    child,
                    (),
                    source,
                    scope_parts,
                    enclosing_kind,
                    out,
                    imports_out,
                    calls_out,
                )
            elif child.type in (
                "if_statement",
                "elif_clause",
                "else_clause",
                "for_statement",
                "while_statement",
                "with_statement",
                "try_statement",
                "except_clause",
                "finally_clause",
                "match_statement",
                "case_clause",
                "block",
                "ERROR",
            ):
                self._walk_container(
                    child, source, scope_parts, enclosing_kind, out, imports_out, calls_out
                )
            else:
                _collect_calls_in_expr(child, source, enclosing_qname, calls_out)

    def _handle_decorated(
        self,
        wrapper: tree_sitter.Node,
        source: bytes,
        scope_parts: list[str],
        enclosing_kind: SymbolKind,
        out: list[ParsedSymbol],
        imports_out: list[ParsedImport],
        calls_out: list[ParsedCall],
    ) -> None:
        enclosing_qname = ".".join(scope_parts)
        decorators: list[str] = []
        for child in wrapper.named_children:
            if child.type == "decorator":
                decorators.append(_node_text(child, source).strip())
                _collect_calls_in_expr(child, source, enclosing_qname, calls_out)
        definition = wrapper.child_by_field_name("definition")
        if definition is None:
            return
        dec_tuple = tuple(decorators)
        if definition.type == "class_definition":
            self._handle_class(
                wrapper, definition, dec_tuple, source, scope_parts, out, imports_out, calls_out
            )
        elif definition.type == "function_definition":
            self._handle_function(
                wrapper,
                definition,
                dec_tuple,
                source,
                scope_parts,
                enclosing_kind,
                out,
                imports_out,
                calls_out,
            )

    def _handle_class(
        self,
        span_node: tree_sitter.Node,
        defn: tree_sitter.Node,
        decorators: tuple[str, ...],
        source: bytes,
        scope_parts: list[str],
        out: list[ParsedSymbol],
        imports_out: list[ParsedImport],
        calls_out: list[ParsedCall],
    ) -> None:
        name_node = defn.child_by_field_name("name")
        if name_node is None or name_node.is_missing or name_node.has_error:
            return
        name = _node_text(name_node, source).strip()
        if not name.isidentifier():
            return
        body = defn.child_by_field_name("body")
        if body is None or body.is_missing:
            return
        parent_qname = ".".join(scope_parts)
        qname = f"{parent_qname}.{name}"
        start_line, end_line = _line_span(span_node)

        out.append(
            ParsedSymbol(
                name=name,
                qualified_name=qname,
                kind=SymbolKind.CLASS,
                start_line=start_line,
                end_line=end_line,
                signature=_extract_signature(defn, body, source),
                docstring=_extract_docstring(body, source),
                decorators=decorators,
                bases=_extract_class_bases(defn, source),
                parent_qualified_name=parent_qname,
            )
        )
        if body is not None:
            self._walk_container(
                body, source, [*scope_parts, name], SymbolKind.CLASS, out, imports_out, calls_out
            )

    def _handle_function(
        self,
        span_node: tree_sitter.Node,
        defn: tree_sitter.Node,
        decorators: tuple[str, ...],
        source: bytes,
        scope_parts: list[str],
        enclosing_kind: SymbolKind,
        out: list[ParsedSymbol],
        imports_out: list[ParsedImport],
        calls_out: list[ParsedCall],
    ) -> None:
        name_node = defn.child_by_field_name("name")
        if name_node is None or name_node.is_missing or name_node.has_error:
            return
        name = _node_text(name_node, source).strip()
        if not name.isidentifier():
            return
        params = defn.child_by_field_name("parameters")
        if params is None or params.is_missing or params.has_error:
            return
        body = defn.child_by_field_name("body")
        if body is None or body.is_missing:
            return
        parent_qname = ".".join(scope_parts)
        qname = f"{parent_qname}.{name}"
        start_line, end_line = _line_span(span_node)
        kind = SymbolKind.METHOD if enclosing_kind is SymbolKind.CLASS else SymbolKind.FUNCTION

        out.append(
            ParsedSymbol(
                name=name,
                qualified_name=qname,
                kind=kind,
                start_line=start_line,
                end_line=end_line,
                signature=_extract_signature(defn, body, source),
                docstring=_extract_docstring(body, source),
                is_async=_is_async_function(defn),
                decorators=decorators,
                parent_qualified_name=parent_qname,
                branch_count=_count_branch_nodes(body),
            )
        )
        if body is not None:
            self._walk_container(
                body, source, [*scope_parts, name], kind, out, imports_out, calls_out
            )


def _extract_class_bases(defn: tree_sitter.Node, source: bytes) -> tuple[str, ...]:
    """Extract base class expressions from a ``class_definition`` node."""
    superclasses = defn.child_by_field_name("superclasses")
    if superclasses is None:
        return ()
    bases: list[str] = []
    for child in superclasses.named_children:
        if child.is_missing or child.has_error or child.type in ("ERROR", "keyword_argument"):
            continue
        target = child.child_by_field_name("value") if child.type == "subscript" else child
        if target is None or target.type not in ("identifier", "attribute"):
            continue
        text = _node_text(target, source).strip()
        if text:
            bases.append(text)
    return tuple(bases)


def _collect_calls_in_expr(
    node: tree_sitter.Node,
    source: bytes,
    enclosing_symbol: str,
    calls_out: list[ParsedCall],
) -> None:
    """Recursively collect ``call`` nodes within an expression or statement subtree."""
    if node.type in ("function_definition", "class_definition", "decorated_definition"):
        return
    if node.type == "call":
        func_node = node.child_by_field_name("function")
        if func_node is not None and not func_node.is_missing and not func_node.has_error:
            start_line, end_line = _line_span(node)
            if func_node.type == "identifier":
                name = _node_text(func_node, source).strip()
                if name.isidentifier():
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
            elif func_node.type == "attribute":
                obj_node = func_node.child_by_field_name("object")
                attr_node = func_node.child_by_field_name("attribute")
                if (
                    obj_node is not None
                    and attr_node is not None
                    and not attr_node.is_missing
                    and not attr_node.has_error
                ):
                    attr_name = _node_text(attr_node, source).strip()
                    receiver = _node_text(obj_node, source).strip()
                    callee_expr = _node_text(func_node, source).strip()
                    if attr_name.isidentifier() and receiver:
                        calls_out.append(
                            ParsedCall(
                                callee_expr=callee_expr,
                                callee_name=attr_name,
                                receiver=receiver,
                                enclosing_symbol=enclosing_symbol,
                                start_line=start_line,
                                end_line=end_line,
                            )
                        )
    for child in node.named_children:
        _collect_calls_in_expr(child, source, enclosing_symbol, calls_out)


def _extract_import_statement(node: tree_sitter.Node, source: bytes) -> list[ParsedImport]:
    start_line, end_line = _line_span(node)
    found: list[ParsedImport] = []
    for child in node.named_children:
        if child.is_missing or child.has_error or child.type == "ERROR":
            continue
        if child.type == "dotted_name":
            mod_text = _node_text(child, source).strip()
            if mod_text:
                found.append(
                    ParsedImport(
                        kind="import",
                        module=mod_text,
                        name=None,
                        alias=None,
                        level=0,
                        start_line=start_line,
                        end_line=end_line,
                    )
                )
        elif child.type == "aliased_import":
            name_node = child.child_by_field_name("name")
            alias_node = child.child_by_field_name("alias")
            if name_node is not None and not name_node.is_missing:
                mod_text = _node_text(name_node, source).strip()
                if mod_text:
                    found.append(
                        ParsedImport(
                            kind="import",
                            module=mod_text,
                            name=None,
                            alias=(
                                _node_text(alias_node, source).strip()
                                if alias_node and not alias_node.is_missing
                                else None
                            ),
                            level=0,
                            start_line=start_line,
                            end_line=end_line,
                        )
                    )
    return found


def _extract_import_from_statement(node: tree_sitter.Node, source: bytes) -> list[ParsedImport]:
    start_line, end_line = _line_span(node)
    mod_node = node.child_by_field_name("module_name")
    level = 0
    module: str | None = None
    if mod_node is not None and not mod_node.is_missing and not mod_node.has_error:
        if mod_node.type == "relative_import":
            for part in mod_node.named_children:
                if part.type == "import_prefix":
                    level = _node_text(part, source).count(".")
                elif part.type == "dotted_name":
                    module = _node_text(part, source).strip()
        elif mod_node.type == "dotted_name":
            module = _node_text(mod_node, source).strip()

    found: list[ParsedImport] = []
    seen_import_kw = False
    for child in node.children:
        if child.type == "import":
            seen_import_kw = True
            continue
        if not seen_import_kw or not child.is_named:
            continue
        if child.is_missing or child.has_error or child.type == "ERROR":
            continue
        if child.type == "wildcard_import":
            found.append(
                ParsedImport(
                    kind="from",
                    module=module,
                    name="*",
                    alias=None,
                    level=level,
                    start_line=start_line,
                    end_line=end_line,
                )
            )
        elif child.type == "dotted_name":
            sym_name = _node_text(child, source).strip()
            if sym_name:
                found.append(
                    ParsedImport(
                        kind="from",
                        module=module,
                        name=sym_name,
                        alias=None,
                        level=level,
                        start_line=start_line,
                        end_line=end_line,
                    )
                )
        elif child.type == "aliased_import":
            name_node = child.child_by_field_name("name")
            alias_node = child.child_by_field_name("alias")
            if name_node is not None and not name_node.is_missing:
                sym_name = _node_text(name_node, source).strip()
                if sym_name:
                    found.append(
                        ParsedImport(
                            kind="from",
                            module=module,
                            name=sym_name,
                            alias=(
                                _node_text(alias_node, source).strip()
                                if alias_node and not alias_node.is_missing
                                else None
                            ),
                            level=level,
                            start_line=start_line,
                            end_line=end_line,
                        )
                    )
    return found


def _extract_dunder_all(root: tree_sitter.Node, source: bytes) -> tuple[str, ...] | None:
    """Extract static ``__all__ = [...]`` or ``__all__ = (...)`` string names at module level."""
    for child in root.named_children:
        if child.type != "expression_statement" or child.named_child_count != 1:
            continue
        expr = child.named_children[0]
        if expr.type != "assignment":
            continue
        left = expr.child_by_field_name("left")
        right = expr.child_by_field_name("right")
        if left is None or right is None or _node_text(left, source).strip() != "__all__":
            continue
        if right.type not in ("list", "tuple"):
            return None
        names: list[str] = []
        for elem in right.named_children:
            if elem.type == "string":
                val = _unquote_string_literal(_node_text(elem, source))
                if val is not None:
                    names.append(val)
        return tuple(names)
    return None

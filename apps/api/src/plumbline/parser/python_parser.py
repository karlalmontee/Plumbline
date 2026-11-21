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

from plumbline.db.models import SymbolKind
from plumbline.parser.base import ParsedSymbol, ParseResult

_PY_LANGUAGE = tree_sitter.Language(tree_sitter_python.language())
_STRING_PREFIX_RE = re.compile(r"^[rRuUbBfF]{0,2}")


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


class PythonTreeSitterParser:
    """Tree-sitter parser adapter for Python source files."""

    @property
    def language(self) -> str:
        return "python"

    def parse(self, path: str, source: bytes) -> ParseResult:
        parser = tree_sitter.Parser(_PY_LANGUAGE)
        tree = parser.parse(source)
        root = tree.root_node
        mod_name = module_name_from_path(path)

        total_lines = max(1, len(source.splitlines()))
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

        self._walk_container(
            container=root,
            source=source,
            scope_parts=[mod_name],
            enclosing_kind=SymbolKind.MODULE,
            out=symbols,
        )

        return ParseResult(
            path=path,
            language=self.language,
            module_name=mod_name,
            symbols=tuple(symbols),
            has_errors=bool(root.has_error),
        )

    def _walk_container(
        self,
        container: tree_sitter.Node,
        source: bytes,
        scope_parts: list[str],
        enclosing_kind: SymbolKind,
        out: list[ParsedSymbol],
    ) -> None:
        for child in container.named_children:
            if child.type == "decorated_definition":
                self._handle_decorated(child, source, scope_parts, enclosing_kind, out)
            elif child.type == "class_definition":
                self._handle_class(child, child, (), source, scope_parts, out)
            elif child.type == "function_definition":
                self._handle_function(child, child, (), source, scope_parts, enclosing_kind, out)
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
            ):
                self._walk_container(child, source, scope_parts, enclosing_kind, out)

    def _handle_decorated(
        self,
        wrapper: tree_sitter.Node,
        source: bytes,
        scope_parts: list[str],
        enclosing_kind: SymbolKind,
        out: list[ParsedSymbol],
    ) -> None:
        decorators = tuple(
            _node_text(c, source).strip() for c in wrapper.named_children if c.type == "decorator"
        )
        definition = wrapper.child_by_field_name("definition")
        if definition is None:
            return
        if definition.type == "class_definition":
            self._handle_class(wrapper, definition, decorators, source, scope_parts, out)
        elif definition.type == "function_definition":
            self._handle_function(
                wrapper, definition, decorators, source, scope_parts, enclosing_kind, out
            )

    def _handle_class(
        self,
        span_node: tree_sitter.Node,
        defn: tree_sitter.Node,
        decorators: tuple[str, ...],
        source: bytes,
        scope_parts: list[str],
        out: list[ParsedSymbol],
    ) -> None:
        name_node = defn.child_by_field_name("name")
        if name_node is None:
            return
        name = _node_text(name_node, source)
        parent_qname = ".".join(scope_parts)
        qname = f"{parent_qname}.{name}"
        body = defn.child_by_field_name("body")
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
                parent_qualified_name=parent_qname,
            )
        )
        if body is not None:
            self._walk_container(body, source, [*scope_parts, name], SymbolKind.CLASS, out)

    def _handle_function(
        self,
        span_node: tree_sitter.Node,
        defn: tree_sitter.Node,
        decorators: tuple[str, ...],
        source: bytes,
        scope_parts: list[str],
        enclosing_kind: SymbolKind,
        out: list[ParsedSymbol],
    ) -> None:
        name_node = defn.child_by_field_name("name")
        if name_node is None:
            return
        name = _node_text(name_node, source)
        parent_qname = ".".join(scope_parts)
        qname = f"{parent_qname}.{name}"
        body = defn.child_by_field_name("body")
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
            )
        )
        if body is not None:
            self._walk_container(body, source, [*scope_parts, name], kind, out)

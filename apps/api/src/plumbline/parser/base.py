"""Parser adapter interface and shared syntax records (spec section 4, prompt step 10)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from plumbline.db.models import ParseStatus, SymbolKind


@dataclass(frozen=True, slots=True)
class ParsedImport:
    """A single import binding extracted from a source file."""

    kind: Literal["import", "from"]
    module: str | None
    name: str | None
    alias: str | None = None
    level: int = 0
    start_line: int = 1
    end_line: int = 1

    @property
    def local_name(self) -> str:
        """The identifier bound in the importing module's namespace."""
        if self.alias:
            return self.alias
        if self.kind == "from":
            return self.name or ""
        return (self.module or "").split(".", 1)[0]


@dataclass(frozen=True, slots=True)
class ParsedCall:
    """A single call site extracted from source code."""

    callee_expr: str
    callee_name: str
    receiver: str | None
    enclosing_symbol: str
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class ParsedRoute:
    """An HTTP/WebSocket route decorator extracted from a FastAPI or Flask handler."""

    framework: Literal["fastapi", "flask"]
    http_methods: tuple[str, ...]
    route_path: str
    handler_symbol: str
    decorator: str
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class ParsedSymbol:
    """A single symbol extracted from source code with 1-based inclusive line spans."""

    name: str
    qualified_name: str
    kind: SymbolKind
    start_line: int
    end_line: int
    signature: str | None = None
    docstring: str | None = None
    is_async: bool = False
    decorators: tuple[str, ...] = ()
    bases: tuple[str, ...] = ()
    parent_qualified_name: str | None = None
    branch_count: int = 0


@dataclass(frozen=True, slots=True)
class ParsedExport:
    """A single export declaration or re-export extracted from a JS/TS module."""

    name: str
    local_name: str | None = None
    source: str | None = None
    is_default: bool = False
    is_wildcard: bool = False
    start_line: int = 1
    end_line: int = 1


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Structured output of parsing a single file as pure data."""

    path: str
    language: str
    module_name: str
    symbols: tuple[ParsedSymbol, ...]
    imports: tuple[ParsedImport, ...] = ()
    exports: tuple[ParsedExport, ...] = ()
    calls: tuple[ParsedCall, ...] = ()
    routes: tuple[ParsedRoute, ...] = ()
    unsupported_frameworks: tuple[str, ...] = ()
    dunder_all: tuple[str, ...] | None = None
    has_errors: bool = False
    parse_status: ParseStatus = ParseStatus.OK
    line_count: int = 0
    error_count: int = 0
    error_message: str | None = None


class LanguageParser(Protocol):
    """Adapter interface implemented by each language-specific Tree-sitter parser."""

    @property
    def language(self) -> str: ...

    def parse(self, path: str, source: bytes) -> ParseResult: ...


class ParserRegistry:
    """Maps canonical language names (from the file scanner) to parser adapters."""

    def __init__(self, parsers: list[LanguageParser] | None = None) -> None:
        self._parsers: dict[str, LanguageParser] = {}
        for parser in parsers or []:
            self.register(parser)

    def register(self, parser: LanguageParser) -> None:
        self._parsers[parser.language] = parser

    def get(self, language: str) -> LanguageParser | None:
        return self._parsers.get(language)

    def supported_languages(self) -> tuple[str, ...]:
        return tuple(sorted(self._parsers))

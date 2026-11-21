"""Parser adapter interface and shared syntax records (spec section 4, prompt step 10)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from plumbline.db.models import SymbolKind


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
    parent_qualified_name: str | None = None


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Structured output of parsing a single file as pure data."""

    path: str
    language: str
    module_name: str
    symbols: tuple[ParsedSymbol, ...]
    has_errors: bool = False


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

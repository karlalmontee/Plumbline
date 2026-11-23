"""Tree-sitter parsing layer (spec section 4)."""

from plumbline.parser.base import (
    LanguageParser,
    ParsedCall,
    ParsedImport,
    ParsedRoute,
    ParsedSymbol,
    ParseResult,
    ParserRegistry,
)
from plumbline.parser.coverage import (
    ParserCoverage,
    StatusCoverage,
    compute_coverage,
    parse_file_safe,
    parse_snapshot,
)
from plumbline.parser.imports import ModuleResolver, ResolvedImport
from plumbline.parser.python_parser import PythonTreeSitterParser, module_name_from_path

__all__ = [
    "LanguageParser",
    "ModuleResolver",
    "ParseResult",
    "ParsedCall",
    "ParsedImport",
    "ParsedRoute",
    "ParsedSymbol",
    "ParserCoverage",
    "ParserRegistry",
    "PythonTreeSitterParser",
    "ResolvedImport",
    "StatusCoverage",
    "compute_coverage",
    "module_name_from_path",
    "parse_file_safe",
    "parse_snapshot",
]

"""Tree-sitter parsing layer (spec section 4)."""

from plumbline.parser.base import (
    LanguageParser,
    ParsedCall,
    ParsedExport,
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
from plumbline.parser.ts_imports import (
    TsConfigPaths,
    TypeScriptImportResolver,
    load_tsconfig_paths,
)
from plumbline.parser.typescript_parser import (
    JavaScriptTreeSitterParser,
    TypeScriptTreeSitterParser,
    ts_module_name_from_path,
)

__all__ = [
    "JavaScriptTreeSitterParser",
    "LanguageParser",
    "ModuleResolver",
    "ParseResult",
    "ParsedCall",
    "ParsedExport",
    "ParsedImport",
    "ParsedRoute",
    "ParsedSymbol",
    "ParserCoverage",
    "ParserRegistry",
    "PythonTreeSitterParser",
    "ResolvedImport",
    "StatusCoverage",
    "TsConfigPaths",
    "TypeScriptImportResolver",
    "TypeScriptTreeSitterParser",
    "compute_coverage",
    "load_tsconfig_paths",
    "module_name_from_path",
    "parse_file_safe",
    "parse_snapshot",
    "ts_module_name_from_path",
]

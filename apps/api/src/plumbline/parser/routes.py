"""FastAPI and Flask route decorator extraction (spec section 4, prompt step 18).

Extracts routes only for supported web frameworks (FastAPI and Flask). Unsupported web
frameworks imported in a file are recorded in ``unsupported_frameworks`` so they appear
in the parser coverage report instead of guessing routes.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal

from plumbline.db.models import SymbolKind
from plumbline.parser.base import ParsedImport, ParsedRoute, ParsedSymbol

_UNSUPPORTED_FRAMEWORKS: dict[str, str] = {
    "aiohttp": "aiohttp",
    "bottle": "bottle",
    "django": "django",
    "falcon": "falcon",
    "litestar": "litestar",
    "pyramid": "pyramid",
    "quart": "quart",
    "sanic": "sanic",
    "starlette": "starlette",
    "starlite": "litestar",
    "tornado": "tornado",
}

_FASTAPI_METHODS = frozenset(
    {"get", "post", "put", "delete", "patch", "options", "head", "trace", "websocket", "api_route"}
)
_FLASK_METHODS = frozenset({"route", "get", "post", "put", "delete", "patch"})

_DECORATOR_CALL_RE = re.compile(
    r"""^@\s*(?P<target>[\w.]+)\.(?P<attr>[A-Za-z_]\w*)\s*\((?P<args>.*)\)\s*$""",
    re.DOTALL,
)
_FIRST_STRING_ARG_RE = re.compile(
    r"""^\s*(?:path\s*=\s*|rule\s*=\s*)?(?P<quote>["'])(?P<value>[^"']*)(?P=quote)"""
)
_METHODS_KW_RE = re.compile(r"""\bmethods\s*=\s*[\[\(](?P<body>[^\]\)]*)[\]\)]""")
_QUOTED_STR_RE = re.compile(r"""["']([A-Za-z]+)["']""")


def detect_frameworks(
    imports: Sequence[ParsedImport],
) -> tuple[set[Literal["fastapi", "flask"]], tuple[str, ...]]:
    """Classify supported (FastAPI/Flask) and unsupported web frameworks from file imports."""
    supported: set[Literal["fastapi", "flask"]] = set()
    unsupported: set[str] = set()

    for imp in imports:
        if not imp.module:
            continue
        root_pkg = imp.module.split(".", 1)[0].lower()
        if root_pkg == "fastapi":
            supported.add("fastapi")
        elif root_pkg == "flask":
            supported.add("flask")
        elif root_pkg in _UNSUPPORTED_FRAMEWORKS:
            unsupported.add(_UNSUPPORTED_FRAMEWORKS[root_pkg])

    # FastAPI apps commonly import Starlette types (e.g. Request/JSONResponse) alongside FastAPI.
    if "fastapi" in supported:
        unsupported.discard("starlette")

    return supported, tuple(sorted(unsupported))


def _parse_methods_kw(args_text: str, default: tuple[str, ...]) -> tuple[str, ...]:
    match = _METHODS_KW_RE.search(args_text)
    if not match:
        return default
    found = [m.upper() for m in _QUOTED_STR_RE.findall(match.group("body"))]
    return tuple(found) if found else default


def extract_routes(
    imports: Sequence[ParsedImport],
    symbols: Sequence[ParsedSymbol],
) -> tuple[tuple[ParsedRoute, ...], tuple[str, ...]]:
    """Extract FastAPI/Flask route decorators and report any unsupported frameworks."""
    supported, unsupported = detect_frameworks(imports)
    if not supported:
        return (), unsupported

    routes: list[ParsedRoute] = []
    for sym in symbols:
        if sym.kind not in (SymbolKind.FUNCTION, SymbolKind.METHOD) or not sym.decorators:
            continue
        for dec in sym.decorators:
            match = _DECORATOR_CALL_RE.match(dec.strip())
            if not match:
                continue
            attr = match.group("attr")
            args_text = match.group("args")

            framework: Literal["fastapi", "flask"] | None = None
            methods: tuple[str, ...] = ()

            if attr == "route" and "flask" in supported:
                framework = "flask"
                methods = _parse_methods_kw(args_text, ("GET",))
            elif attr == "api_route" and "fastapi" in supported:
                framework = "fastapi"
                methods = _parse_methods_kw(args_text, ("GET",))
            elif attr == "websocket" and "fastapi" in supported:
                framework = "fastapi"
                methods = ("WEBSOCKET",)
            elif "fastapi" in supported and attr in _FASTAPI_METHODS:
                framework = "fastapi"
                methods = (attr.upper(),)
            elif "flask" in supported and attr in _FLASK_METHODS:
                framework = "flask"
                methods = (attr.upper(),)

            if framework is None:
                continue

            path_match = _FIRST_STRING_ARG_RE.match(args_text)
            if not path_match:
                continue
            route_path = path_match.group("value")
            routes.append(
                ParsedRoute(
                    framework=framework,
                    http_methods=methods,
                    route_path=route_path,
                    handler_symbol=sym.qualified_name,
                    decorator=dec.strip(),
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                )
            )

    return tuple(routes), unsupported

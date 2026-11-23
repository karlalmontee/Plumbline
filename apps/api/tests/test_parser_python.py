"""Tests for Tree-sitter Python symbol extraction against fixtures/py_basic (step 10)."""

from __future__ import annotations

from pathlib import Path

from plumbline.db.models import SymbolKind
from plumbline.parser import (
    ParsedSymbol,
    ParserRegistry,
    PythonTreeSitterParser,
    module_name_from_path,
)

# Repo root is three levels above apps/api/tests/test_parser_python.py
FIXTURE_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_basic"


def _parse_fixture(rel_path: str) -> tuple[list[str], dict[str, ParsedSymbol]]:
    raw = (FIXTURE_ROOT / rel_path).read_bytes()
    result = PythonTreeSitterParser().parse(rel_path, raw)
    assert result.language == "python"
    assert result.has_errors is False
    lines = raw.decode("utf-8").splitlines()
    return lines, {s.qualified_name: s for s in result.symbols}


def _span_text(lines: list[str], sym: ParsedSymbol) -> str:
    return "\n".join(lines[sym.start_line - 1 : sym.end_line])


def test_module_name_from_path() -> None:
    assert module_name_from_path("pkg/__init__.py") == "pkg"
    assert module_name_from_path("pkg/service.py") == "pkg.service"
    assert module_name_from_path("app.py") == "app"
    assert module_name_from_path("src/a/b/c.pyi") == "src.a.b.c"


def test_parser_registry_registers_python_adapter() -> None:
    registry = ParserRegistry([PythonTreeSitterParser()])
    assert registry.supported_languages() == ("python",)
    assert isinstance(registry.get("python"), PythonTreeSitterParser)
    assert registry.get("rust") is None


def test_parse_pkg_init_extracts_module_and_function() -> None:
    lines, by_qname = _parse_fixture("pkg/__init__.py")

    assert set(by_qname) == {"pkg", "pkg.version"}
    mod = by_qname["pkg"]
    assert mod.kind is SymbolKind.MODULE
    assert mod.docstring == "Basic fixture package."
    assert (mod.start_line, mod.end_line) == (1, len(lines))

    fn = by_qname["pkg.version"]
    assert fn.kind is SymbolKind.FUNCTION
    assert fn.name == "version"
    assert fn.is_async is False
    assert fn.docstring == "Return the fixture package version."
    assert fn.signature == "def version() -> str:"
    assert (fn.start_line, fn.end_line) == (4, 6)
    assert _span_text(lines, fn).startswith("def version() -> str:")
    assert _span_text(lines, fn).endswith('return "0.1.0"')


def test_parse_service_extracts_decorated_class_methods_async_and_nested() -> None:
    lines, by_qname = _parse_fixture("pkg/service.py")

    assert set(by_qname) == {
        "pkg.service",
        "pkg.service.AuthService",
        "pkg.service.AuthService.login",
        "pkg.service.AuthService.login.normalize",
        "pkg.service.AuthService.refresh",
        "pkg.service.AuthService.default",
        "pkg.service.AuthService.is_valid_issuer",
    }

    cls = by_qname["pkg.service.AuthService"]
    assert cls.kind is SymbolKind.CLASS
    assert cls.decorators == ("@dataclass",)
    assert cls.docstring == "Handles user login."
    assert (cls.start_line, cls.end_line) == (6, 30)
    assert _span_text(lines, cls).startswith("@dataclass")
    assert _span_text(lines, cls).endswith("return bool(name)")

    login = by_qname["pkg.service.AuthService.login"]
    assert login.kind is SymbolKind.METHOD
    assert login.is_async is False
    assert login.parent_qualified_name == "pkg.service.AuthService"
    assert (login.start_line, login.end_line) == (12, 18)
    assert _span_text(lines, login).lstrip().startswith("def login(self, username: str) -> str:")

    nested = by_qname["pkg.service.AuthService.login.normalize"]
    assert nested.kind is SymbolKind.FUNCTION
    assert nested.parent_qualified_name == "pkg.service.AuthService.login"
    assert (nested.start_line, nested.end_line) == (15, 16)
    assert _span_text(lines, nested).lstrip().startswith("def normalize(raw: str) -> str:")

    refresh = by_qname["pkg.service.AuthService.refresh"]
    assert refresh.kind is SymbolKind.METHOD
    assert refresh.is_async is True
    assert refresh.docstring == "Refresh an existing token asynchronously."
    assert (refresh.start_line, refresh.end_line) == (20, 22)
    assert _span_text(lines, refresh).lstrip().startswith("async def refresh(")

    default_m = by_qname["pkg.service.AuthService.default"]
    assert default_m.kind is SymbolKind.METHOD
    assert default_m.decorators == ("@classmethod",)
    assert (default_m.start_line, default_m.end_line) == (24, 26)
    assert _span_text(lines, default_m).lstrip().startswith("@classmethod")

    static_m = by_qname["pkg.service.AuthService.is_valid_issuer"]
    assert static_m.kind is SymbolKind.METHOD
    assert static_m.decorators == ("@staticmethod",)
    assert (static_m.start_line, static_m.end_line) == (28, 30)
    assert _span_text(lines, static_m).lstrip().startswith("@staticmethod")


def test_parse_utils_extracts_sync_async_decorated_nested_and_nested_class() -> None:
    lines, by_qname = _parse_fixture("pkg/utils.py")

    assert set(by_qname) == {
        "pkg.utils",
        "pkg.utils.add",
        "pkg.utils.fetch_value",
        "pkg.utils.outer",
        "pkg.utils.outer.inner",
        "pkg.utils.Container",
        "pkg.utils.Container.Item",
        "pkg.utils.Container.Item.label",
    }

    add = by_qname["pkg.utils.add"]
    assert add.kind is SymbolKind.FUNCTION
    assert (add.start_line, add.end_line) == (6, 8)
    assert _span_text(lines, add).startswith("def add(a: int, b: int) -> int:")

    fetch = by_qname["pkg.utils.fetch_value"]
    assert fetch.kind is SymbolKind.FUNCTION
    assert fetch.is_async is True
    assert (fetch.start_line, fetch.end_line) == (11, 13)
    assert _span_text(lines, fetch).startswith("async def fetch_value(key: str) -> str:")

    outer = by_qname["pkg.utils.outer"]
    assert outer.kind is SymbolKind.FUNCTION
    assert outer.decorators == ("@lru_cache(maxsize=16)",)
    assert (outer.start_line, outer.end_line) == (16, 23)
    assert _span_text(lines, outer).startswith("@lru_cache(maxsize=16)")
    assert _span_text(lines, outer).endswith("return inner(x) + 1")

    inner = by_qname["pkg.utils.outer.inner"]
    assert inner.kind is SymbolKind.FUNCTION
    assert inner.parent_qualified_name == "pkg.utils.outer"
    assert (inner.start_line, inner.end_line) == (20, 21)

    item = by_qname["pkg.utils.Container.Item"]
    assert item.kind is SymbolKind.CLASS
    assert item.parent_qualified_name == "pkg.utils.Container"
    assert (item.start_line, item.end_line) == (29, 31)

    label = by_qname["pkg.utils.Container.Item.label"]
    assert label.kind is SymbolKind.METHOD
    assert label.parent_qualified_name == "pkg.utils.Container.Item"
    assert (label.start_line, label.end_line) == (30, 31)
    assert _span_text(lines, label).lstrip().startswith("def label(self) -> str:")


def test_extracts_call_sites_and_class_bases() -> None:
    src = (
        b"import pkg.mod as m\n"
        b"\n"
        b"class Child(Base, m.Mixin, Generic[int], metaclass=Meta):\n"
        b"    def run(self) -> int:\n"
        b"        self.helper()\n"
        b"        cls_val = m.compute(local_fn(1))\n"
        b"        return cls_val\n"
    )
    parser = PythonTreeSitterParser()
    res = parser.parse("pkg/child.py", src)

    by_qname = {s.qualified_name: s for s in res.symbols}
    assert by_qname["pkg.child.Child"].bases == ("Base", "m.Mixin", "Generic")

    call_tuples = [(c.enclosing_symbol, c.receiver, c.callee_name, c.start_line) for c in res.calls]
    assert ("pkg.child.Child.run", "self", "helper", 5) in call_tuples
    assert ("pkg.child.Child.run", "m", "compute", 6) in call_tuples
    assert ("pkg.child.Child.run", None, "local_fn", 6) in call_tuples

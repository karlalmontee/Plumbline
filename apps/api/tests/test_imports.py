"""Tests for Python import extraction, module resolution, re-exports and __all__ (step 11)."""

from __future__ import annotations

from pathlib import Path

from plumbline.parser import ModuleResolver, ParseResult, PythonTreeSitterParser, ResolvedImport

FIXTURE_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_imports"


def _parse_repo(root: Path) -> list[ParseResult]:
    parser = PythonTreeSitterParser()
    results: list[ParseResult] = []
    for py_file in sorted(root.rglob("*.py")):
        rel = py_file.relative_to(root).as_posix()
        results.append(parser.parse(rel, py_file.read_bytes()))
    return results


def _by_local(resolved: tuple[ResolvedImport, ...]) -> dict[str, ResolvedImport]:
    return {item.raw.local_name: item for item in resolved}


def test_resolves_absolute_aliased_relative_and_external_imports() -> None:
    results = _parse_repo(FIXTURE_ROOT)
    resolver = ModuleResolver(results)
    resolved = resolver.resolve_all()

    service_imps = _by_local(resolved["pkg/service.py"])

    # External stdlib imports
    assert service_imps["json"].is_external is True
    assert service_imps["json"].resolution_method == "external"
    assert service_imps["Path"].is_external is True

    # Aliased module import: `import pkg.sub.helpers as helpers_mod`
    h_mod = service_imps["helpers_mod"]
    assert h_mod.is_external is False
    assert h_mod.target_path == "pkg/sub/helpers.py"
    assert h_mod.target_module == "pkg.sub.helpers"
    assert h_mod.resolution_method == "module_attr"
    assert h_mod.raw.alias == "helpers_mod"

    # Relative aliased import: `from .sub.helpers import helper as help_fn`
    h_fn = service_imps["help_fn"]
    assert h_fn.is_external is False
    assert h_fn.target_path == "pkg/sub/helpers.py"
    assert h_fn.target_symbol == "pkg.sub.helpers.helper"
    assert h_fn.raw.level == 1
    assert h_fn.raw.alias == "help_fn"
    assert h_fn.resolution_method == "import_map"


def test_resolves_parent_relative_import() -> None:
    results = _parse_repo(FIXTURE_ROOT)
    resolver = ModuleResolver(results)
    resolved = resolver.resolve_all()

    helpers_imps = _by_local(resolved["pkg/sub/helpers.py"])
    auth = helpers_imps["AuthService"]
    assert auth.is_external is False
    assert auth.raw.level == 2
    assert auth.target_path == "pkg/service.py"
    assert auth.target_symbol == "pkg.service.AuthService"
    assert auth.resolution_method == "import_map"


def test_resolves_init_reexports_aliased_and_wildcard_with_dunder_all() -> None:
    results = _parse_repo(FIXTURE_ROOT)
    resolver = ModuleResolver(results)
    resolved = resolver.resolve_all()

    consumer_imps = _by_local(resolved["pkg/consumer.py"])

    # Re-exported directly via pkg/__init__.py
    auth = consumer_imps["AuthService"]
    assert auth.is_external is False
    assert auth.is_reexport is True
    assert auth.target_path == "pkg/service.py"
    assert auth.target_symbol == "pkg.service.AuthService"
    assert auth.resolution_method == "reexport"

    # Aliased re-export via pkg/__init__.py (`from .sub.helpers import helper as public_helper`)
    pub = consumer_imps["public_helper"]
    assert pub.is_external is False
    assert pub.is_reexport is True
    assert pub.target_path == "pkg/sub/helpers.py"
    assert pub.target_symbol == "pkg.sub.helpers.helper"
    assert pub.resolution_method == "reexport"

    # Wildcard re-export via pkg/sub/__init__.py (`from .helpers import *`) respecting __all__
    sub_helper = consumer_imps["helper"]
    assert sub_helper.is_external is False
    assert sub_helper.is_reexport is True
    assert sub_helper.target_path == "pkg/sub/helpers.py"
    assert sub_helper.target_symbol == "pkg.sub.helpers.helper"
    assert sub_helper.resolution_method == "reexport"

    # Submodule import: `from pkg import service as svc_mod`
    svc = consumer_imps["svc_mod"]
    assert svc.is_external is False
    assert svc.target_path == "pkg/service.py"
    assert svc.target_module == "pkg.service"
    assert svc.target_symbol is None

    # External third-party package
    ext = consumer_imps["ext_pkg"]
    assert ext.is_external is True
    assert ext.target_path is None
    assert ext.resolution_method == "external"


def test_dunder_all_controls_public_exports() -> None:
    results = _parse_repo(FIXTURE_ROOT)
    resolver = ModuleResolver(results)

    # helpers.py defines __all__ = ["helper"], excluding _private_helper
    sub_exports = resolver.get_exports("pkg.sub")
    assert set(sub_exports) == {"helper"}
    assert sub_exports["helper"] == ("pkg/sub/helpers.py", "pkg.sub.helpers.helper")

    # pkg/__init__.py defines __all__ = ["AuthService", "public_helper"]
    pkg_exports = resolver.get_exports("pkg")
    assert set(pkg_exports) == {"AuthService", "public_helper"}
    assert pkg_exports["AuthService"] == ("pkg/service.py", "pkg.service.AuthService")
    assert pkg_exports["public_helper"] == ("pkg/sub/helpers.py", "pkg.sub.helpers.helper")


def test_escaping_relative_import_and_reexport_cycle_do_not_crash() -> None:
    parser = PythonTreeSitterParser()
    a = parser.parse("a/__init__.py", b"from b import thing\nfrom ....outside import nope\n")
    b = parser.parse("b/__init__.py", b"from a import thing\n")
    resolver = ModuleResolver([a, b])

    res_a = _by_local(resolver.resolve_file(a))
    assert res_a["nope"].is_external is True
    assert res_a["thing"].is_external is False
    assert res_a["thing"].target_path == "b/__init__.py"

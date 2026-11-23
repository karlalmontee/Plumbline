"""Runner exercising import_map, module_attr, reexport, and textual fallback."""

import app.base
import app.utils as u
from app import format_banner, tax
from app.utils import build_report as make_report
from app.utils import clean_input


def run_import_map(raw: str) -> str:
    cleaned = clean_input(raw)
    return make_report(cleaned)


def run_module_attr(raw: str) -> object:
    _cleaned = u.clean_input(raw)
    return app.base.RootService()


def run_reexport(title: str, amount: float) -> tuple[str, float]:
    return format_banner(title), tax(amount)


def run_untyped_plugins(plugin: object, handler: object) -> None:
    plugin.special_hook("x")
    handler.custom_dispatch("y")

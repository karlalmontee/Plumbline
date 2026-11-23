"""Utility functions exercising local_scope calls."""


def clean_input(raw: str) -> str:
    return raw.strip()


def format_banner(title: str) -> str:
    return f"=== {title} ==="


def compute_tax(amount: float) -> float:
    return amount * 0.1


def build_report(raw: str) -> str:
    def wrap_line(text: str) -> str:
        return f"[{text}]"

    cleaned = clean_input(raw)
    return wrap_line(cleaned)

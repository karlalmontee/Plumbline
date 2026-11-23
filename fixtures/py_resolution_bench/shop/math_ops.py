"""Low-level math helpers with explicit __all__."""

__all__ = ["round_cents", "percent_of"]


def round_cents(value: float) -> float:
    return round(value, 2)


def percent_of(value: float, pct: float) -> float:
    return round_cents(value * (pct / 100.0))


def _internal_scale(value: float) -> float:
    return value * 100.0

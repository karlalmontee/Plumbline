"""Pricing functions exercising local_scope, recursion, and class static/class methods."""


def clamp_rate(rate: float) -> float:
    return max(0.0, min(1.0, rate))


def apply_discount(amount: float, rate: float) -> float:
    def format_delta(delta: float) -> float:
        return round(delta, 2)

    safe_rate = clamp_rate(rate)
    return amount - format_delta(amount * safe_rate)


def compute_subtotal(items: list[float]) -> float:
    if not items:
        return 0.0
    return items[0] + compute_subtotal(items[1:])


class PriceTag:
    def __init__(self, amount: float) -> None:
        self.amount = amount

    @classmethod
    def zero(cls) -> "PriceTag":
        return cls(0.0)

    @staticmethod
    def label(amount: float) -> str:
        return f"${amount:.2f}"


def make_free_tag() -> tuple[PriceTag, str]:
    tag = PriceTag.zero()
    text = PriceTag.label(0.0)
    return tag, text

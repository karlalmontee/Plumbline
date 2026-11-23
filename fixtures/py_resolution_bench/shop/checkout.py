"""CheckoutService exercising self_method, cls, inheritance, and super()."""

from .base import StoreService


class CheckoutService(StoreService):
    def compute_fee(self, subtotal: float) -> float:
        return subtotal * 0.05

    @classmethod
    def currency(cls) -> str:
        return "USD"

    @classmethod
    def build_config(cls) -> tuple[str, str]:
        cur = cls.currency()
        reg = cls.default_region()
        return cur, reg

    def run_checkout(self, order_id: str, subtotal: float) -> float:
        def inner_check() -> bool:
            return self.validate_order(order_id)

        inner_check()
        self.record_audit(order_id)
        _desc = super().summary()
        return self.compute_fee(subtotal)

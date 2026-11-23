"""OrderService subclass exercising self_method and inheritance resolution."""

from .base import BaseService


class OrderService(BaseService):
    def calculate(self, subtotal: float) -> float:
        return subtotal

    @classmethod
    def default_currency(cls) -> str:
        return "USD"

    @classmethod
    def make_default(cls) -> "OrderService":
        _cur = cls.default_currency()
        return cls.from_env()

    def process(self, payload: str, subtotal: float) -> float:
        self.validate(payload)
        self.audit("order")
        _desc = super().describe()
        return self.calculate(subtotal)

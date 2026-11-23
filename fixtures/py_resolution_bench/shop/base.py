"""Base service hierarchy for inheritance and self/cls method resolution."""


class AuditBase:
    def record_audit(self, event: str) -> str:
        return f"audit:{event}"

    @classmethod
    def default_region(cls) -> str:
        return "us-east"


class StoreService(AuditBase):
    def validate_order(self, order_id: str) -> bool:
        return len(order_id) > 0

    def summary(self) -> str:
        return "store-service"

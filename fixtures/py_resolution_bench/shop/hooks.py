"""Plugin hook definitions for unresolved textual fallback tests."""


def emit_receipt(order_id: str) -> str:
    return f"receipt:{order_id}"


def notify_warehouse(order_id: str) -> str:
    return f"warehouse:{order_id}"

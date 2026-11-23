"""Reporting service adding extra coverage across all resolution methods."""

import math

import shop
import shop.pricing as pricing_mod
from shop import percent_of, subtotal
from shop.base import StoreService
from shop.hooks import emit_receipt as send_receipt
from shop.math_ops import round_cents


def _header(title: str) -> str:
    return title.upper()


class ReportBuilder(StoreService):
    def format_line(self, label: str, value: float) -> str:
        return f"{label}: {round_cents(value)}"

    def build(self, order_id: str, items: list[float], notifier: object) -> str:
        title = _header(order_id)
        self.validate_order(order_id)
        self.record_audit("report")
        raw_total = subtotal(items)
        tax = percent_of(raw_total, 8.0)
        tag_text = pricing_mod.PriceTag.label(raw_total + tax)
        line = self.format_line(title, shop.round_cents(raw_total + tax))
        send_receipt(order_id)
        notifier.notify_warehouse(order_id)
        _ceil = math.ceil(raw_total)
        return f"{line} ({tag_text})"

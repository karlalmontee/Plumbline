"""Workflow module exercising import_map, module_attr, reexport, textual, and hard cases."""

import json

import shop
import shop.base
import shop.pricing as pr
from shop import apply_discount, round_cents, subtotal
from shop import math_ops as mo
from shop.checkout import CheckoutService
from shop.math_ops import *  # noqa: F403
from shop.pricing import PriceTag
from shop.pricing import clamp_rate as bound_rate


def flow_imports(amount: float, rate: float) -> tuple[float, PriceTag, float]:
    clamped = bound_rate(rate)
    pct = percent_of(amount, 10.0)
    tag = PriceTag(amount)
    free = PriceTag.zero()
    _reg = CheckoutService.default_region()
    return clamped + pct, tag if amount else free, 0.0


def flow_module_attrs(amount: float, rate: float) -> tuple[float, float, object]:
    a = pr.clamp_rate(rate)
    b = mo.round_cents(amount)
    c = shop.base.StoreService()
    d = shop.apply_discount(amount, rate)
    return a + b, d, c


def flow_reexports(items: list[float], rate: float) -> float:
    sub = subtotal(items)
    disc = apply_discount(sub, rate)
    return round_cents(disc)


def flow_dynamic_and_external(
    order_id: str,
    amount: float,
    hook_client: object,
    bus: object,
) -> str:
    hook_client.emit_receipt(order_id)
    bus.notify_warehouse(order_id)
    svc = CheckoutService()
    svc.compute_fee(amount)
    return json.dumps({"order_id": order_id, "amount": amount})

"""Module alpha participating in a deliberate import cycle with pkg.beta."""

from pkg.beta import beta_step
from pkg.core import base_token


def alpha_step(n: int) -> str:
    if n <= 0:
        return base_token()
    return beta_step(n - 1)

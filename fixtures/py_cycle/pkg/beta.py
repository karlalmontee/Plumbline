"""Module beta participating in a deliberate import cycle with pkg.alpha."""

from pkg.alpha import alpha_step


def beta_step(n: int) -> str:
    return alpha_step(n)

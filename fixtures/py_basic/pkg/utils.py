"""Standalone sync, async, decorated and nested functions."""

from functools import lru_cache


def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


async def fetch_value(key: str) -> str:
    """Fetch a value asynchronously."""
    return key


@lru_cache(maxsize=16)
def outer(x: int) -> int:
    """Outer function containing a nested helper."""

    def inner(y: int) -> int:
        return y * 2

    return inner(x) + 1


class Container:
    """Outer class with a nested class."""

    class Item:
        def label(self) -> str:
            return "item"

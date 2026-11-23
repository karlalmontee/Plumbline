"""Helper module with parent-relative import and explicit __all__."""

from ..service import AuthService

__all__ = ["helper"]


def helper() -> str:
    return AuthService.__name__


def _private_helper() -> str:
    return "hidden"

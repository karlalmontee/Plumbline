"""Module with valid symbols surrounding a syntax-broken function."""


def before_error(a: int) -> int:
    return a * 2


def broken_header(x, :
    return x


class RecoveredService:
    def run(self) -> str:
        return "ok"


def after_error() -> bool:
    return True

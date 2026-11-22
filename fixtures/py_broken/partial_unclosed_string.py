import os


def good_before_unclosed() -> str:
    return os.name


BROKEN_TEXT = "this string literal is never closed

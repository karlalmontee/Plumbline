"""Plugin targets for unresolved textual REFERENCES fallback."""


def special_hook(item: str) -> str:
    return item


def custom_dispatch(name: str) -> str:
    return name

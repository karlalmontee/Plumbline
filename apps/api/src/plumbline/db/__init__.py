"""SQLite persistence: connection, migrations, typed models and a thin repository layer."""

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.store import (
    ConstraintViolation,
    ConstraintViolationError,
    NotFound,
    NotFoundError,
    Store,
)

__all__ = [
    "ConstraintViolation",
    "ConstraintViolationError",
    "NotFound",
    "NotFoundError",
    "Store",
    "apply_migrations",
    "connect",
]

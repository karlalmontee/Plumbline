"""Production ASGI entrypoint configured from environment variables (step 50)."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

from plumbline.api.app import create_app
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.store import Store


def create_app_from_env() -> FastAPI:
    """Create a FastAPI app backed by ``PLUMBLINE_DB`` (default: ``.plumbline/plumbline.db``)."""
    raw_db = os.environ.get("PLUMBLINE_DB", ".plumbline/plumbline.db").strip()
    if raw_db and raw_db != ":memory:":
        db_path = Path(raw_db)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = connect(db_path)
    else:
        conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    return create_app(store=store)


app = create_app_from_env()
